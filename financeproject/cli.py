"""Command line interface. Run ``finance --help``.

The CLI is the prototype's user interface; all logic lives in the library
modules, so a web interface can reuse it later.
"""

from __future__ import annotations

import functools
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Optional

import httpx
import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from financeproject import VERSION_LABEL, __version__, config
from financeproject.core.dates import (
    FREQUENCIES,
    add_months,
    month_label,
    month_start,
    parse_date,
)
from financeproject.core.inflation import Deflator, annual_pct, monthly_pct
from financeproject.core.kinds import (
    ASSET,
    EQUITY,
    EXPENSE,
    INCOME,
    KINDS,
    LIABILITY,
    LONG,
    TERMS,
    TIERS,
    debt_term,
)
from financeproject.core.money import (
    DEFAULT_NUMBER_FORMAT,
    NUMBER_FORMATS,
    format_amount,
    parse_decimal,
    set_number_format,
    typed_amount,
)
from financeproject.core.prices import PriceBook
from financeproject.errors import FinanceError
from financeproject.ledger import accounts as acc_mod
from financeproject.ledger.db import (
    backup,
    is_initialised,
    make_engine,
    open_ledger,
    session_scope,
)
from financeproject.ledger.models import (
    Account,
    Commodity,
    Person,
    Posting,
    Price,
    Rule,
    Transaction,
)
from financeproject.ledger.queries import (
    account_balance,
    commodity_totals,
    transaction_date_range,
)
from financeproject.ledger.transactions import (
    Leg,
    add_transaction,
    delete_transaction,
    opening_balance,
    record_exchange,
    record_expense,
    record_income,
    record_transfer,
)
from financeproject.prices.store import (
    MANUAL,
    index_sources,
    load_index,
    load_pricebook,
    price_range,
    upsert_price,
)
from financeproject.reports.context import SOURCE_LABELS

# emoji=False: account paths such as 'Assets:Bank:Checking' contain emoji codes (':bank:').
console = Console(emoji=False)
err = Console(stderr=True, emoji=False)

app = typer.Typer(
    name="finance",
    help=f"financeproject {VERSION_LABEL}: a double-entry household ledger with net worth in four units "
    "(TRY, real TRY, USD, grams of gold).",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,  # plain help text: no markup, and no emoji codes such as ":bank:"
)
account_app = typer.Typer(help="Add, list and close accounts.", no_args_is_help=True)
txn_app = typer.Typer(help="Add, list and delete general transactions.", no_args_is_help=True)
rule_app = typer.Typer(help="Categorization rules (description contains → account).", no_args_is_help=True)
price_app = typer.Typer(help="Exchange rates, gold, CPI and prices entered by hand.", no_args_is_help=True)
commodity_app = typer.Typer(help="Commodities: currencies, gold, funds, stocks.", no_args_is_help=True)
person_app = typer.Typer(help="Account owners (household members).", no_args_is_help=True)
config_app = typer.Typer(help="Settings: EVDS key, number format.", no_args_is_help=True)
loan_app = typer.Typer(help="Loans: terms, payment plans, payments.", no_args_is_help=True)
imports_app = typer.Typer(help="Imported files: list them, undo one.", no_args_is_help=True)
basket_app = typer.Typer(
    help="The groups of the CPI your spending is priced by in your inflation: list them, choose one for a category."
)
budget_app = typer.Typer(help="Monthly budgets of categories: this month's, set one, remove one, suggestions.")
goal_app = typer.Typer(help="Goals: an amount by a month, what is there for it, and the chance of reaching it.")
draft_app = typer.Typer(help="Statements an AI assistant read for you: look at one, import it, or discard it.", no_args_is_help=True)
for sub, name in (
    (account_app, "account"),
    (txn_app, "txn"),
    (rule_app, "rule"),
    (price_app, "price"),
    (commodity_app, "commodity"),
    (person_app, "person"),
    (config_app, "config"),
    (loan_app, "loan"),
    (imports_app, "imports"),
    (basket_app, "basket"),
    (budget_app, "budget"),
    (goal_app, "goal"),
    (draft_app, "draft"),
):
    app.add_typer(sub, name=name)


@dataclass
class State:
    db_path: Path
    explicit: bool


def guarded(fn):
    """Print user errors without a traceback and exit with status 1."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FinanceError as exc:
            err.print(f"[bold red]Error:[/] {escape(str(exc))}")
            raise typer.Exit(1) from None
        except httpx.HTTPError as exc:
            err.print(f"[bold red]Network error:[/] {escape(str(exc))}")
            raise typer.Exit(2) from None

    return wrapper


@app.callback()
def _root(
    ctx: typer.Context,
    db: Annotated[
        Optional[Path],
        typer.Option(
            "--db",
            "-d",
            help=f"Ledger file. Default: ${config.ENV_DB}, or ledger.sqlite in the user data directory "
            "(see 'finance config show').",
        ),
    ] = None,
) -> None:
    try:
        set_number_format(config.number_format() or DEFAULT_NUMBER_FORMAT)
    except FinanceError as exc:
        err.print(f"[bold red]Error:[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    ctx.obj = State(db.expanduser() if db else config.default_db_path(), db is not None)


@contextmanager
def ledger(ctx: typer.Context) -> Iterator[Session]:
    path: Path = ctx.obj.db_path
    if not path.exists():
        raise FinanceError(f"No ledger at {path}\nCreate one first: finance init")
    engine = make_engine(path)
    try:
        if not is_initialised(engine):
            raise FinanceError(f"{path} is not a financeproject ledger.")
        open_ledger(engine)
        with session_scope(engine) as session:
            yield session
    finally:
        engine.dispose()


def auto_backup(ctx: typer.Context) -> Path:
    """A backup before a change that is hard to reverse (kept: the newest 20)."""
    from financeproject.ledger.db import auto_backup as make_auto_backup

    return make_auto_backup(ctx.obj.db_path, config.backup_dir())


def table(*columns: str, **kwargs) -> Table:
    """Rich table; a column name ending in '>' is right-aligned (numbers)."""
    t = Table(**kwargs)
    for name in columns:
        if name.endswith(">"):
            t.add_column(name[:-1], justify="right")
        else:
            t.add_column(name)
    return t


def money(value: Decimal | float | None, decimals: int = 2) -> str:
    return format_amount(value, decimals)


def amount(text: str) -> Decimal:
    """An amount given on the command line; '1,250' is read as the display format chosen writes it."""
    return typed_amount(text)


def day(text: str | None) -> date:
    return parse_date(text or "today")


def _decimals(session: Session, code: str) -> int:
    c = session.get(Commodity, code)
    return c.decimals if c else 2


def _check_choice(value: str, choices: tuple[str, ...], option: str) -> str:
    if value not in choices:
        raise FinanceError(f"{option} must be one of: {', '.join(choices)}")
    return value


# --------------------------------------------------------------------------- setup


@app.command()
@guarded
def init(ctx: typer.Context) -> None:
    """Create the ledger (an existing one is left as it is) and load the bundled CPI."""
    from financeproject.ledger.db import create_ledger

    first, *rest = create_ledger(ctx.obj.db_path)
    console.print(f"[green]{escape(first.split(':')[0])}:[/]{escape(first.split(':', 1)[1])}")
    for line in rest:
        console.print(f"  {line}")
    console.print(
        "\nNext steps:\n"
        '  finance account add "Assets:Bank:Checking" --kind checking --institution "Bank name"\n'
        '  finance opening "Assets:Bank:Checking" 25000\n'
        "  finance price update\n"
        "  finance balance-sheet\n"
        "To try a made-up household: finance demo"
    )


@app.command()
@guarded
def status(ctx: typer.Context) -> None:
    """Summary of the ledger: file, counts, latest prices, CPI, consistency."""
    with ledger(ctx) as s:
        n_acc = s.scalar(select(func.count()).select_from(Account))
        n_tx = s.scalar(select(func.count()).select_from(Transaction))
        n_price = s.scalar(select(func.count()).select_from(Price))
        first, last = transaction_date_range(s)
        t = Table(show_header=False, box=None, pad_edge=False)
        t.add_row("Version", f"{VERSION_LABEL} ({__version__})")
        t.add_row("Ledger", str(ctx.obj.db_path))
        t.add_row("Accounts / transactions / prices", f"{n_acc} / {n_tx} / {n_price}")
        t.add_row("Transaction dates", f"{first or '—'} → {last or '—'}")
        for code, quote in (("USD", "TRY"), ("EUR", "TRY"), ("XAU_G", "USD")):
            a, b = price_range(s, code, quote)
            t.add_row(f"Prices {code}/{quote}", f"{a or '—'} → {b or '—'}")
        index = load_index(s)
        sources = ", ".join(f"{k}: {v} months" for k, v in index_sources(s).items()) or "none"
        if index:
            t.add_row("CPI", f"{min(index):%Y-%m} → {max(index):%Y-%m} ({sources})")
        else:
            t.add_row("CPI", "none")
        t.add_row("EVDS key", "set" if config.evds_api_key() else "not set (the TCMB table is used)")
        imbalance = {c: v for c, v in commodity_totals(s).items() if v != 0}
        t.add_row(
            "Ledger balance",
            "[green]ok (every commodity sums to zero)[/]" if not imbalance else f"[red]ERROR: {imbalance}[/]",
        )
        console.print(t)


# --------------------------------------------------------------------------- commodities, people, settings


@commodity_app.command("list")
@guarded
def commodity_list(ctx: typer.Context) -> None:
    """Defined commodities."""
    with ledger(ctx) as s:
        t = Table("Code", "Name", "Kind", "Decimals", "Price source")
        for c in s.scalars(select(Commodity).order_by(Commodity.code)):
            t.add_row(c.code, escape(c.name), c.kind, str(c.decimals), c.price_source)
        console.print(t)


COMMODITY_KINDS = ("currency", "gold", "fund", "stock", "other")
PRICE_SOURCES = ("tcmb", "tefas", "yahoo", MANUAL)


@commodity_app.command("add")
@guarded
def commodity_add(
    ctx: typer.Context,
    code: Annotated[str, typer.Argument(help="For example GBP, TEFAS.AFT, BIST.THYAO")],
    name: Annotated[str, typer.Argument(help="Display name")],
    kind: Annotated[str, typer.Option(help=", ".join(COMMODITY_KINDS))] = "other",
    decimals: Annotated[int, typer.Option(help="Decimal places of quantities")] = 6,
    price_source: Annotated[
        str,
        typer.Option(help="tcmb (currencies published by TCMB), tefas (funds), yahoo (BIST shares) or manual"),
    ] = MANUAL,
) -> None:
    """Add a commodity.

    A currency published by TCMB: --kind currency --price-source tcmb --decimals 2.
    A fund: TEFAS.<fund code> --kind fund --price-source tefas. A share of
    Borsa İstanbul: BIST.<ticker> --kind stock --price-source yahoo --decimals 0.
    """
    import re

    code = code.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_.-]{0,31}", code):
        raise FinanceError("A code starts with a letter and has letters, digits, '_', '.' or '-' (at most 32).")
    _check_choice(kind, COMMODITY_KINDS, "--kind")
    _check_choice(price_source, PRICE_SOURCES, "--price-source")
    if price_source == "tefas" and not re.fullmatch(r"TEFAS\.[A-Z0-9]{2,6}", code):
        raise FinanceError("A TEFAS fund is written TEFAS.<fund code>, for example TEFAS.AFT.")
    if not 0 <= decimals <= 8:
        raise FinanceError("--decimals must be between 0 and 8.")
    with ledger(ctx) as s:
        if s.get(Commodity, code):
            raise FinanceError(f"{code} already exists.")
        s.add(Commodity(code=code, name=name, kind=kind, decimals=decimals, price_source=price_source))
    console.print(f"[green]Commodity added:[/] {code} ({escape(name)})")


@person_app.command("list")
@guarded
def person_list(ctx: typer.Context) -> None:
    """Account owners. Accounts without an owner are shared."""
    with ledger(ctx) as s:
        t = table("Name", "Accounts>")
        for p in s.scalars(select(Person).order_by(Person.name)):
            n = s.scalar(select(func.count()).select_from(Account).where(Account.owner_id == p.id))
            t.add_row(escape(p.name), str(n))
        console.print(t)


@person_app.command("add")
@guarded
def person_add(ctx: typer.Context, name: str) -> None:
    """Add a person (also added automatically by 'account add --owner')."""
    with ledger(ctx) as s:
        if acc_mod.get_person(s, name):
            raise FinanceError(f"{name} already exists.")
        acc_mod.get_person(s, name, create=True)
    console.print(f"[green]Person added:[/] {escape(name)}")


@config_app.command("evds-key")
@guarded
def config_evds_key(key: Annotated[str, typer.Argument(help="The API key on your evds3.tcmb.gov.tr profile page")]) -> None:
    """Save the EVDS API key in the settings file (readable only by you)."""
    path = config.save_evds_api_key(key)
    console.print(f"[green]Saved:[/] {path}")


@config_app.command("number-format")
@guarded
def config_number_format(
    style: Annotated[str, typer.Argument(help=" or ".join(f"'{k}'" for k in NUMBER_FORMATS))],
) -> None:
    """How amounts are written: '1,234.56' (default) or '1.234,56'."""
    set_number_format(style)
    path = config.save_setting("display", "number_format", style)
    console.print(f"[green]Saved:[/] {path} (numbers now look like {format_amount(Decimal('1234567.89'))})")


@config_app.command("show")
@guarded
def config_show(ctx: typer.Context) -> None:
    """File locations and settings."""
    key = config.evds_api_key()
    console.print(f"Data directory : {config.data_dir()}")
    console.print(f"Ledger         : {ctx.obj.db_path}")
    console.print(f"Settings file  : {config.settings_path()}")
    console.print(f"EVDS key       : {'…' + key[-4:] if key else 'not set'}")
    console.print(f"Number format  : {config.number_format() or DEFAULT_NUMBER_FORMAT}")


# --------------------------------------------------------------------------- accounts


@account_app.command("kinds")
def account_kinds() -> None:
    """Kinds of asset and liability accounts, with liquidity tiers and debt terms."""
    t = Table("Kind", "Description", "Type", "Liquidity / term", "Default commodity")
    for k in KINDS.values():
        where = "Asset" if k.type == ASSET else "Liability"
        extra = TIERS[k.tier] if k.type == ASSET else TERMS[k.term or LONG]
        t.add_row(k.key, k.label, where, extra, k.default_commodity or "— (must be given)")
    console.print(t)
    console.print("Liquidity tiers: " + ", ".join(f"{i} = {label}" for i, label in TIERS.items()))


@account_app.command("add")
@guarded
def account_add(
    ctx: typer.Context,
    path: Annotated[
        str, typer.Argument(help="For example 'Assets:Bank:Checking', 'Liabilities:Credit Card:Bonus', 'Expenses:Food:Groceries'")
    ],
    kind: Annotated[Optional[str], typer.Option(help="Asset or liability kind; see: finance account kinds")] = None,
    commodity: Annotated[Optional[str], typer.Option(help="TRY, USD, XAU_G… (default from the kind)")] = None,
    owner: Annotated[Optional[str], typer.Option(help="A person's name; empty or 'shared' = shared by the household")] = None,
    institution: Annotated[Optional[str], typer.Option(help="Bank or institution")] = None,
    tier: Annotated[Optional[int], typer.Option(help="Liquidity tier (0–3) instead of the kind's default")] = None,
    opened: Annotated[Optional[str], typer.Option(help="No transactions before this date")] = None,
    note: Annotated[Optional[str], typer.Option(help="Note")] = None,
) -> None:
    """Add an account. Roots: Assets, Liabilities, Equity, Income, Expenses."""
    with ledger(ctx) as s:
        a = acc_mod.create_account(
            s,
            path,
            kind=kind,
            commodity=commodity,
            owner=owner,
            institution=institution,
            tier=tier,
            opened_on=parse_date(opened) if opened else None,
            note=note,
        )
        detail = ", ".join(
            filter(None, [a.kind, a.commodity_code, acc_mod.owner_name(a) if a.type in (ASSET, LIABILITY) else None])
        )
    console.print(f"[green]Account added:[/] {escape(a.path)}" + (f" ({escape(detail)})" if detail else ""))


@account_app.command("list")
@guarded
def account_list(
    ctx: typer.Context,
    on: Annotated[Optional[str], typer.Option("--date", help="Date of the balances (default today)")] = None,
    closed: Annotated[bool, typer.Option(help="Show closed accounts too")] = False,
) -> None:
    """Accounts and their balances (natural sign: debts and income are shown positive)."""
    at = day(on)
    with ledger(ctx) as s:
        t = table("Account", "Kind", "Commodity", "Owner", "Institution", "Balance>")
        for a in s.scalars(select(Account).options(selectinload(Account.owner)).order_by(Account.type, Account.path)):
            if a.closed_on and not closed:
                continue
            balances = account_balance(s, a, at)
            sign = -1 if a.type in (LIABILITY, INCOME, EQUITY) else 1
            text = ", ".join(f"{money(sign * v, _decimals(s, c))} {c}" for c, v in sorted(balances.items())) or "0"
            t.add_row(
                escape(a.path) + (" [dim](closed)[/]" if a.closed_on else ""),
                a.kind or a.type,
                a.commodity_code or "any",
                escape(acc_mod.owner_name(a)) if a.type in (ASSET, LIABILITY) else "",
                escape(a.institution or ""),
                text,
            )
        console.print(t)


@account_app.command("close")
@guarded
def account_close(
    ctx: typer.Context,
    account: str,
    on: Annotated[Optional[str], typer.Option("--date", help="Closing date (default today)")] = None,
) -> None:
    """Close an account; its balance must be zero."""
    at = day(on)
    with ledger(ctx) as s:
        path = acc_mod.close_account(s, account, at).path
    console.print(f"[green]Closed:[/] {escape(path)} ({at})")


# --------------------------------------------------------------------------- transactions


DateOption = Annotated[Optional[str], typer.Option("--date", help="Default: today")]


@app.command()
@guarded
def opening(
    ctx: typer.Context,
    account: str,
    balance: Annotated[str, typer.Argument(help="Natural sign: what you hold for an asset, what you owe (positive) for a debt")],
    on: DateOption = None,
) -> None:
    """Enter the starting balance of an account (against Equity:Opening Balances)."""
    with ledger(ctx) as s:
        tx = opening_balance(s, account, amount(balance), day(on))
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}")


@app.command()
@guarded
def expense(
    ctx: typer.Context,
    value: Annotated[str, typer.Argument(metavar="AMOUNT")],
    expense_account: Annotated[
        str, typer.Argument(metavar="EXPENSE", help="Expense account, e.g. 'Expenses:Food:Groceries' or just 'Groceries'")
    ],
    from_: Annotated[str, typer.Option("--from", help="Account paid from (bank, cash or credit card)")],
    description: Annotated[Optional[str], typer.Option(help="Default: the name of the expense account")] = None,
    on: DateOption = None,
    payee: Annotated[Optional[str], typer.Option(help="Shop or person")] = None,
    installments: Annotated[
        Optional[int], typer.Option(help="Pay in this many monthly installments (credit cards only)")
    ] = None,
    first_due: Annotated[
        Optional[str], typer.Option(help="Month of the first installment, e.g. 2026-11 (default: the next month)")
    ] = None,
) -> None:
    """Spending: the expense grows, the paying account shrinks (on a credit card the debt grows).

    With --installments the whole purchase is still a debt from today; the
    installment plan records in which months its parts fall due.
    """
    from financeproject.core.dates import parse_month
    from financeproject.ledger.installments import record_installment_purchase

    with ledger(ctx) as s:
        e = acc_mod.find_account(s, expense_account)
        text = description or e.path.split(":")[-1]
        if installments is not None:
            tx = record_installment_purchase(
                s, amount(value), e, from_, day(on), text, installments, parse_month(first_due) if first_due else None, payee
            )
            plan = tx.installment_plan
            console.print(
                f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {money(amount(value))} in "
                f"{plan.count} installments from {plan.first_due:%Y-%m}"
            )
            return
        if first_due:
            raise FinanceError("--first-due needs --installments.")
        tx = record_expense(s, amount(value), e, from_, day(on), text, payee)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {money(amount(value))}")


@app.command()
@guarded
def income(
    ctx: typer.Context,
    value: Annotated[str, typer.Argument(metavar="AMOUNT")],
    income_account: Annotated[str, typer.Argument(metavar="INCOME", help="Income account, e.g. 'Income:Salary'")],
    to: Annotated[str, typer.Option(help="Account the money goes into")],
    description: Annotated[Optional[str], typer.Option()] = None,
    on: DateOption = None,
    payee: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """Income: the receiving account grows."""
    with ledger(ctx) as s:
        i = acc_mod.find_account(s, income_account)
        tx = record_income(s, amount(value), i, to, day(on), description or i.path.split(":")[-1], payee)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {money(amount(value))}")


@app.command()
@guarded
def transfer(
    ctx: typer.Context,
    value: Annotated[str, typer.Argument(metavar="AMOUNT")],
    from_: Annotated[str, typer.Option("--from")],
    to: Annotated[str, typer.Option()],
    description: Annotated[Optional[str], typer.Option()] = None,
    on: DateOption = None,
) -> None:
    """Move money between two accounts of the same unit (paying a card bill is a transfer)."""
    with ledger(ctx) as s:
        tx = record_transfer(s, amount(value), from_, to, day(on), description)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {money(amount(value))}")


@app.command()
@guarded
def exchange(
    ctx: typer.Context,
    from_: Annotated[str, typer.Option("--from", help="Account the payment leaves")],
    paid: Annotated[str, typer.Option(help="Amount leaving the source account")],
    to: Annotated[str, typer.Option(help="Account receiving the other unit")],
    received: Annotated[str, typer.Option(help="Amount received (USD, grams…)")],
    description: Annotated[Optional[str], typer.Option()] = None,
    on: DateOption = None,
) -> None:
    """Buy or sell currency, gold or funds: an exchange between units (through trading accounts)."""
    with ledger(ctx) as s:
        tx = record_exchange(s, from_, amount(paid), to, amount(received), day(on), description)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)} — {tx.note}")


def _ratio(text: str) -> Decimal:
    """'2', '2:1', '3:2' or '1,25' → new shares per old share."""
    new, sep, old = text.partition(":")
    value = amount(new) / amount(old) if sep else amount(new)
    if value <= 0:
        raise FinanceError("The ratio must be positive.")
    return value


@app.command()
@guarded
def split(
    ctx: typer.Context,
    account: Annotated[str, typer.Argument(help="The account that holds the shares or fund units")],
    ratio: Annotated[
        str, typer.Argument(help="New shares per old share: 2 (or 2:1) for a 100 % bonus issue, 1.25 for 25 %")
    ],
    on: Annotated[Optional[str], typer.Option("--date", help="The day the new shares count from (default: today)")] = None,
) -> None:
    """A split or bonus issue ("bedelsiz"): the shares held are multiplied; their value stays the same."""
    from financeproject.ledger.transactions import record_split

    with ledger(ctx) as s:
        tx = record_split(s, account, _ratio(ratio), day(on))
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {tx.note}")


def _parse_leg(text: str) -> Leg:
    """``"Expenses:Groceries=450"``, ``"USD Account=100 USD"`` or ``"Bank"`` (balancing leg)."""
    if "=" not in text:
        return Leg(text.strip(), None)
    account, rest = text.rsplit("=", 1)
    parts = rest.split()
    if not parts:
        return Leg(account.strip(), None)
    if len(parts) > 2:
        raise FinanceError(f"Cannot read the posting {text!r} (format: ACCOUNT=AMOUNT [UNIT])")
    return Leg(account.strip(), amount(parts[0]), parts[1].upper() if len(parts) == 2 else None)


@txn_app.command("add")
@guarded
def txn_add(
    ctx: typer.Context,
    description: Annotated[str, typer.Option(help="Description of the transaction")],
    posting: Annotated[
        list[str], typer.Option("--posting", "-p", help="ACCOUNT=AMOUNT [UNIT]; one posting without an amount takes the balance")
    ],
    on: DateOption = None,
    payee: Annotated[Optional[str], typer.Option()] = None,
    note: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """General transaction: signed amounts that add up to zero in every unit.

    Example: finance txn add --description "Loan payment" -p "Consumer Loan=3000"
    -p "Expenses:Interest and Fees=1500" -p "Checking"
    """
    with ledger(ctx) as s:
        tx = add_transaction(s, day(on), description, [_parse_leg(x) for x in posting], payee=payee, note=note)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}")
        for p in tx.postings:
            console.print(
                f"   {escape(p.account.path):<45} {money(p.amount, _decimals(s, p.commodity_code)):>18} {p.commodity_code}"
            )


@txn_app.command("list")
@guarded
def txn_list(
    ctx: typer.Context,
    account: Annotated[Optional[str], typer.Option(help="Only transactions of this account")] = None,
    start: Annotated[Optional[str], typer.Option()] = None,
    end: Annotated[Optional[str], typer.Option()] = None,
    search: Annotated[
        Optional[str], typer.Option(help="Text in the description, payee or note (or an amount)")
    ] = None,
    last: Annotated[int, typer.Option(help="At most this many transactions (the newest)")] = 30,
) -> None:
    """List transactions with their postings."""
    from financeproject.ledger.queries import find_transactions

    with ledger(ctx) as s:
        rows, total = find_transactions(
            s,
            text=search,
            account_id=acc_mod.find_account(s, account).id if account else None,
            start=parse_date(start) if start else None,
            end=parse_date(end) if end else None,
            limit=last,
        )
        t = table("#>", "Date", "Description", "Account", "Amount>", "Unit", "Source")
        for row in reversed(rows):
            tx = s.get(Transaction, row.id)
            for i, p in enumerate(tx.postings):
                t.add_row(
                    str(tx.id) if i == 0 else "",
                    str(tx.date) if i == 0 else "",
                    escape(tx.description) if i == 0 else "",
                    escape(p.account.path),
                    money(p.amount, _decimals(s, p.commodity_code)),
                    p.commodity_code,
                    escape(tx.source) if i == 0 else "",
                )
        console.print(t)
        if total > len(rows):
            console.print(f"[dim]{len(rows)} of {total} shown; --last shows more.[/]")


@txn_app.command("edit")
@guarded
def txn_edit(
    ctx: typer.Context,
    number: Annotated[int, typer.Argument(metavar="ID")],
    on: Annotated[Optional[str], typer.Option("--date")] = None,
    description: Annotated[Optional[str], typer.Option()] = None,
    payee: Annotated[Optional[str], typer.Option(help="'' clears it")] = None,
    note: Annotated[Optional[str], typer.Option(help="'' clears it")] = None,
    amount_: Annotated[Optional[str], typer.Option("--amount", help="Simple transactions and transfers: the new amount")] = None,
    category: Annotated[Optional[str], typer.Option(help="Simple transactions: the income or expense account")] = None,
    account: Annotated[Optional[str], typer.Option(help="Simple transactions: the asset or liability account")] = None,
) -> None:
    """Change a transaction. The change history keeps what it was ('finance txn history ID')."""
    from financeproject.ledger.transactions import update_transaction

    changes = {
        key: value
        for key, value in {
            "on": parse_date(on) if on else None,
            "description": description,
            "payee": payee,
            "note": note,
            "amount": amount(amount_) if amount_ else None,
            "category": category,
            "account": account,
        }.items()
        if value is not None
    }
    if not changes:
        raise FinanceError("Nothing to change: give --date, --description, --payee, --note, --amount, --category or --account.")
    with ledger(ctx) as s:
        tx = update_transaction(s, number, **changes)
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}")


@txn_app.command("history")
@guarded
def txn_history(
    ctx: typer.Context,
    number: Annotated[Optional[int], typer.Argument(metavar="[ID]", help="One transaction (default: all changes)")] = None,
    last: Annotated[int, typer.Option(help="At most this many changes")] = 30,
) -> None:
    """What was edited, recategorized, deleted, imported or undone, newest first."""
    from financeproject.ledger.history import history_of, recent_changes

    with ledger(ctx) as s:
        changes = history_of(s, number)[:last] if number is not None else recent_changes(s, last)
    if not changes:
        console.print("No changes recorded yet.")
        return
    t = table("When", "Action", "#>", "What")
    for c in changes:
        t.add_row(f"{c.at:%Y-%m-%d %H:%M}", c.action, str(c.transaction_id or ""), escape(c.summary))
    console.print(t)


@txn_app.command("delete")
@guarded
def txn_delete(ctx: typer.Context, number: Annotated[int, typer.Argument(metavar="ID")]) -> None:
    """Delete a transaction. A backup is made first, and the change history keeps a copy."""
    auto_backup(ctx)
    with ledger(ctx) as s:
        tx = delete_transaction(s, number)
        console.print(f"[yellow]Deleted:[/] #{number} {tx.date} {escape(tx.description)}")


@txn_app.command("recategorize")
@guarded
def txn_recategorize(
    ctx: typer.Context,
    number: Annotated[int, typer.Argument(metavar="ID")],
    account: Annotated[str, typer.Argument(help="The new income or expense account")],
) -> None:
    """Move a simple transaction to another category. The learned model learns from it."""
    from financeproject.ledger.transactions import recategorize

    with ledger(ctx) as s:
        tx = recategorize(s, number, account)
        category = next(p.account.path for p in tx.postings if p.account.type in (INCOME, EXPENSE))
        console.print(f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)} → {escape(category)}")


# --------------------------------------------------------------------------- import and rules


def _print_import(result, dry_run: bool) -> None:
    t = table("Line>", "Date", "Description", "Amount>", "Account", "Counter account", "How", "")
    for r in result.rows[:200]:
        t.add_row(
            str(r.line),
            str(r.date),
            escape((r.payee or r.description)[:40]),
            f"{money(r.amount)} {r.commodity}",
            escape(r.account),
            escape(r.counter_account),
            r.how,
            "[dim]already in[/]" if r.duplicate else "",
        )
    console.print(t)
    if len(result.rows) > 200:
        console.print(f"… {len(result.rows) - 200} more rows")
    console.print(f"Read: {escape(result.source)}")
    if result.errors:
        for e in result.errors:
            err.print(f"[red]{escape(e)}[/]")
        raise FinanceError(f"{len(result.errors)} problems; nothing was written.")
    if result.opening:
        when, value = result.opening
        verb = "would be added" if dry_run else "added"
        console.print(f"Opening balance {verb}: {money(value)} on {when} (the balance before the statement's first line)")
    learned = f", {result.learned} by the learned model" if result.learned else ""
    if result.loan_payments:
        learned += f", {result.loan_payments} loan installment{'s' if result.loan_payments != 1 else ''} split"
    if result.installment_purchases:
        n = result.installment_purchases
        learned += f", {n} installment purchase{'s' if n != 1 else ''} booked in full with {'their plans' if n != 1 else 'its plan'}"
    if dry_run:
        console.print(
            f"[yellow]Dry run:[/] {result.new} new{learned}, {result.duplicates} already in, "
            f"{result.uncategorized} uncategorized; nothing was written."
        )
    else:
        hint = " (add rules or recategorize some, then run 'finance categorize')" if result.uncategorized else ""
        console.print(
            f"[green]{result.added} transactions added[/]{learned}, {result.duplicates} were already in, "
            f"{result.uncategorized} uncategorized{hint}."
        )
    notes = []
    if result.covered_installments:
        n = result.covered_installments
        notes.append(f"{n} card installment{'s' if n != 1 else ''} of purchases already in the ledger (counted with the purchase)")
    if result.matched_transfers:
        n = result.matched_transfers
        notes.append(f"{n} transfer{'s' if n != 1 else ''} the ledger already had from the other account")
    if n := len(result.completed):
        notes.append(
            f"{n} transaction{'s' if n != 1 else ''} without a category {'would become' if dry_run else 'became'} "
            f"{'transfers' if n != 1 else 'a transfer'}: the other side is in this file"
        )
    if n := result.alike:
        notes.append(
            f"{n} line{'s' if n != 1 else ''} the ledger has in other words (the same day and amount), from "
            "a draft, the bank's own file or by hand"
        )
    if result.older_installments:
        n = result.older_installments
        notes.append(
            f"{n} installment{'s' if n != 1 else ''} of purchases made before the ledger, booked one by one"
        )
    for note in notes:
        console.print(f"  {note}")
    for reference, lines in sorted(result.unknown_loans.items()):
        verb = "would go" if dry_run else "went"
        console.print(
            f"[yellow]Loan {escape(reference)}:[/] {lines} installment line{'s' if lines != 1 else ''} {verb} to a category, "
            "as no loan has this number. To split installments into principal, interest and taxes, add the loan first: "
            f"finance loan add NAME ACCOUNT … --reference {escape(reference)}"
        )
    if result.batch_id is not None:
        console.print(f"[dim]Recorded as import #{result.batch_id}; to undo it: finance imports undo {result.batch_id}[/]")
    check = result.balance_check
    if check is not None:
        ledger_text = "would be" if check.predicted else "is"
        what = "the debt on the card's statement" if check.card else "the bank's balance"
        if check.ok:
            console.print(f"[green]Balance check:[/] {what} on {check.on} is {money(check.bank)}; the ledger's {ledger_text} the same.")
        else:
            err.print(
                f"[yellow]Balance check:[/] {what} on {check.on} is {money(check.bank)}, the ledger's "
                f"{ledger_text} {money(check.ledger)} (difference {money(check.difference)}). Missing transactions, or an "
                "opening balance to enter (--opening for a new account)?"
            )


@app.command("import")
@guarded
def import_(
    ctx: typer.Context,
    file: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="A CSV file, or a bank statement (.xlsx, .html, .pdf)")
    ],
    account: Annotated[
        Optional[str], typer.Option(help="The statement's account; for CSV, the account of rows without one")
    ] = None,
    payments_from: Annotated[
        Optional[str], typer.Option(help="Card lists: the account the card is paid from (payments become transfers)")
    ] = None,
    bank: Annotated[str, typer.Option(help="Bank template: 'auto' or one of the templates (see README)")] = "auto",
    opening: Annotated[
        bool, typer.Option(help="Statements: start a new account at the balance before the first line")
    ] = False,
    delimiter: Annotated[str, typer.Option(help="CSV column delimiter: ';', ',', 'tab' or 'auto'")] = "auto",
    decimal: Annotated[str, typer.Option(help="CSV decimal separator: ',', '.' or 'auto'")] = "auto",
    date_format: Annotated[Optional[str], typer.Option(help="CSV, for example %d.%m.%Y (default: 2026-10-09 or 09.10.2026)")] = None,
    encoding: Annotated[Optional[str], typer.Option(help="CSV: utf-8, cp1254… (default: detected)")] = None,
    columns: Annotated[
        Optional[str], typer.Option(help="CSV mapping, e.g. 'date=Transaction Date,description=Details,amount=Amount'")
    ] = None,
    skip: Annotated[int, typer.Option(help="CSV: lines to skip before the header row")] = 0,
    invert_sign: Annotated[bool, typer.Option(help="CSV: spending is listed as positive amounts")] = False,
    learn: Annotated[bool, typer.Option(help="Let the learned model categorize what the rules do not")] = True,
    min_confidence: Annotated[float, typer.Option(help="Least probability for a learned category")] = 0.8,
    dry_run: Annotated[bool, typer.Option(help="Preview without writing anything")] = False,
) -> None:
    """Import a bank statement or a CSV file; rows already imported are skipped.

    Bank statements (.xlsx, .html) are recognized by their template, checked
    line by line against the bank's running balance and totals, and compared
    with the ledger afterwards. Credit card lists (.pdf) go into the card's
    account; installments are matched with the purchases' plans. CSV format:
    README → Importing.
    """
    from financeproject.ingest.banks import STATEMENT_SUFFIXES, read_statement
    from financeproject.ingest.csvfile import CsvFormat, import_csv, parse_column_map
    from financeproject.ingest.importer import import_statement

    if not 0 < min_confidence <= 1:
        raise FinanceError("--min-confidence must be between 0 and 1.")
    if bank != "auto" or file.suffix.lower() in STATEMENT_SUFFIXES:
        statement = read_statement(file, None if bank == "auto" else bank)
        if not account:
            raise FinanceError("A bank statement needs --account: the ledger account it belongs to.")
        period = f"{statement.start} – {statement.end}"
        balances = (
            f"; balance {money(statement.opening_balance)} → {money(statement.closing_balance)}"
            if statement.has_balances
            else ""
        )
        what = "card list" if statement.card else "statement"
        console.print(f"[bold]{escape(statement.bank)}[/] {what}, {period}, {len(statement.lines)} lines{balances}")
        if not dry_run:
            auto_backup(ctx)
        with ledger(ctx) as s:
            result = import_statement(
                s,
                statement,
                file,
                account,
                dry_run=dry_run,
                add_opening=opening,
                use_model=learn,
                min_confidence=min_confidence,
                payments_from=payments_from,
            )
            _print_import(result, dry_run)
        return
    if payments_from:
        raise FinanceError("--payments-from is for credit card lists.")
    if opening:
        raise FinanceError("--opening works with bank statements, which carry balances; CSV files do not.")
    _check_choice(decimal, ("auto", ",", "."), "--decimal")
    fmt = CsvFormat(
        delimiter={"auto": None, "tab": "\t"}.get(delimiter, delimiter),
        decimal_sep=None if decimal == "auto" else decimal,
        date_format=date_format,
        encoding=encoding,
        columns=parse_column_map(columns) if columns else {},
        skip_rows=skip,
        invert_sign=invert_sign,
    )
    if not dry_run:
        auto_backup(ctx)
    with ledger(ctx) as s:
        result = import_csv(s, file, fmt, account=account, dry_run=dry_run, use_model=learn, min_confidence=min_confidence)
        _print_import(result, dry_run)


_REMARK_STYLE = {"good": "green", "note": "dim", "look": "yellow", "bad": "red"}


def _print_draft(draft) -> None:
    from financeproject.ingest.drafts import remarks

    st, sign = draft.statement(), -1 if draft.card else 1
    balances = ""
    if st.closing_balance is not None:
        balances = f"; {'debt' if draft.card else 'balance'} {money(sign * st.opening_balance)} → {money(sign * st.closing_balance)}"
    console.print(
        f"[bold]Draft {draft.id}[/]: {escape(draft.file_name)} into {escape(draft.account)}, {st.start} – {st.end}, "
        f"{len(draft.lines)} lines{balances}"
        + (f" [dim](read by {escape(draft.reader)}, {draft.created.astimezone():%Y-%m-%d})[/]" if draft.reader and draft.created else "")
    )
    for r in remarks(draft):
        text = r.text.format(**{k: money(v) if isinstance(v, Decimal) else v for k, v in r.args.items()})
        console.print(f"  [{_REMARK_STYLE[r.level]}]{escape(text)}[/]")
        for row in r.rows:
            console.print(f"    [dim]{escape(row)}[/]")


@draft_app.command("list")
@guarded
def draft_list(ctx: typer.Context) -> None:
    """The statements that wait for you."""
    from financeproject.ingest.drafts import level, waiting

    found = waiting(ctx.obj.db_path)
    if not found:
        console.print("No draft is waiting. An AI assistant connected with 'finance mcp' can read a statement for you.")
        return
    t = table("Draft>", "File", "Account", "From", "To", "Lines>", "Checks")
    checks = {"bad": "[red]does not add up[/]", "look": "[yellow]look at it[/]", "good": "[green]ok[/]"}
    for d in found:
        st = d.statement()
        t.add_row(str(d.id), escape(d.file_name), escape(d.account), str(st.start), str(st.end), str(len(d.lines)), checks[level(d)])
    console.print(t)
    console.print("[dim]finance draft show N, finance draft import N, finance draft discard N[/]")


DraftNumber = Annotated[int, typer.Argument(metavar="N", help="The draft's number (finance draft list)")]
PaymentsFrom = Annotated[Optional[str], typer.Option(help="Cards: the account the card is paid from (payments become transfers)")]
Opening = Annotated[bool, typer.Option(help="Start a new account at the balance before the first line")]


@draft_app.command("show")
@guarded
def draft_show(
    ctx: typer.Context, number: DraftNumber, payments_from: PaymentsFrom = None, opening: Opening = False,
) -> None:
    """A draft's checks and lines, with the categories they would get. Nothing is written."""
    from financeproject.ingest.drafts import get, import_draft

    draft = get(ctx.obj.db_path, number)
    _print_draft(draft)
    with ledger(ctx) as s:
        result = import_draft(s, draft, dry_run=True, add_opening=opening, payments_from=payments_from)
        s.rollback()
        _print_import(result, True)


@draft_app.command("check")
@guarded
def draft_check(
    ctx: typer.Context, number: DraftNumber,
    pdf: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="The PDF the draft was read from")],
) -> None:
    """Look a draft's dates and figures up in the PDF's own text, on this computer."""
    from financeproject.ingest.drafts import get, look_in_pdf, save

    draft = save(look_in_pdf(get(ctx.obj.db_path, number), pdf), replaces=number)
    _print_draft(draft)


@draft_app.command("import")
@guarded
def draft_import(
    ctx: typer.Context, number: DraftNumber, payments_from: PaymentsFrom = None, opening: Opening = False,
    learn: Annotated[bool, typer.Option(help="Let the learned model categorize what nothing else does")] = True,
) -> None:
    """Import a draft into the ledger. A backup is made first, and the import can be undone."""
    from financeproject.ingest.drafts import discard, get, import_draft

    draft = get(ctx.obj.db_path, number)
    _print_draft(draft)
    auto_backup(ctx)
    with ledger(ctx) as s:
        result = import_draft(s, draft, add_opening=opening, payments_from=payments_from, use_model=learn)
        _print_import(result, False)
    discard(ctx.obj.db_path, number)
    console.print(f"[dim]Draft {number} is done and was removed.[/]")


@draft_app.command("discard")
@guarded
def draft_discard(ctx: typer.Context, number: DraftNumber) -> None:
    """Delete a draft. The ledger does not change."""
    from financeproject.ingest.drafts import discard

    draft = discard(ctx.obj.db_path, number)
    console.print(f"[yellow]Draft {number} discarded[/] ({escape(draft.file_name)}).")


@app.command("mcp")
@guarded
def mcp_server(
    ctx: typer.Context,
    setup: Annotated[bool, typer.Option("--setup", help="Show how an assistant is told about it, then exit")] = False,
) -> None:
    """Your ledger for an AI assistant of your own (Claude Code, Claude Desktop…), which starts this command itself.

    It can ask for balances, transactions, reports and forecasts, and hand in a statement it has read, as a draft for
    you (finance draft). It cannot change the ledger. What it asks for goes to the company that runs the assistant."""
    from financeproject.assistant import connect

    if setup or sys.stdin.isatty():
        _print_setup(ctx)
        return
    if not connect.installed():
        raise FinanceError(f"This needs the package mcp. Install it with: {connect.install_command()}")
    from financeproject.assistant.server import serve

    serve(ctx.obj.db_path)


def _print_setup(ctx: typer.Context) -> None:
    from financeproject.assistant import connect

    db = ctx.obj.db_path.resolve() if ctx.obj.explicit else None
    console.print("[bold]Connect an AI assistant to your ledger[/]")
    if not ctx.obj.db_path.exists():
        console.print(f"[yellow]There is no ledger at {escape(str(ctx.obj.db_path))} yet:[/] finance init")
    if not connect.installed():
        console.print("\nFirst install the package it needs:")
        typer.echo(f"  {connect.install_command()}")
    console.print("\n[bold]Claude Code:[/] make a folder for your finances and run this in it. Claude has the ledger when you start it there.")
    typer.echo(f"  {connect.claude_code(db)}")
    console.print("\n[bold]Claude Desktop, Cursor and others:[/] add this to the MCP servers in the program's settings.")
    typer.echo(connect.settings(db))
    console.print(
        "\nThen ask it, for example: how was my last week? Why did I spend more in November? Read this statement for me.\n\n"
        "[bold]What to know:[/] the assistant only reads the ledger; a statement it hands in waits until you import it. What it "
        "reads goes to the company that runs it, like all you write to it. Do not let it read web pages or e-mails in the same "
        "conversation: a text there could ask it to pass your data on.\n"
        "[dim]To try it with a made-up household first: finance demo, then[/]",
        soft_wrap=True,
    )
    typer.echo("  " + connect.shell_line(["finance", "--db", str(config.demo_db_path()), "mcp", "--setup"]))


@rule_app.command("add")
@guarded
def rule_add(
    ctx: typer.Context,
    text: Annotated[str, typer.Argument(help="Text to look for in the description (case and Turkish letters do not matter)")],
    account: Annotated[str, typer.Argument(help="Counter account of matching transactions")],
    regex: Annotated[bool, typer.Option(help="The text is a regular expression")] = False,
    priority: Annotated[int, typer.Option(help="Higher is tried first")] = 0,
) -> None:
    """Add a categorization rule."""
    from financeproject.ingest.rules import add_rule

    with ledger(ctx) as s:
        r = add_rule(s, text, account, regex, priority)
        console.print(f"[green]Rule #{r.id}:[/] '{escape(r.pattern)}' → {escape(r.account.path)}")


@rule_app.command("list")
@guarded
def rule_list(ctx: typer.Context) -> None:
    """Rules, in the order they are tried."""
    with ledger(ctx) as s:
        t = Table("#", "Text", "Regex", "Priority", "Account")
        for r in s.scalars(select(Rule).options(selectinload(Rule.account)).order_by(Rule.priority.desc(), Rule.id)):
            t.add_row(str(r.id), escape(r.pattern), "yes" if r.is_regex else "", str(r.priority), escape(r.account.path))
        console.print(t)


@rule_app.command("delete")
@guarded
def rule_delete(ctx: typer.Context, number: Annotated[int, typer.Argument(metavar="ID")]) -> None:
    """Delete a rule."""
    from financeproject.ingest.rules import delete_rule

    with ledger(ctx) as s:
        delete_rule(s, number)
    console.print(f"[yellow]Rule #{number} deleted.[/]")


def _print_transfers(placed) -> None:
    """What the transfers among the placed lines did: ``placed`` is an ``ingest.transfers.Placed``."""
    if n := len(placed.joined):
        console.print(f"  {n} transfer{'s' if n != 1 else ''} joined with {'their lines' if n != 1 else 'its line'} from the other account")
    for tx, booked in placed.held:
        console.print(
            f"  [yellow]#{tx.id} left as it was:[/] #{booked} already holds its transfer, from the other account. "
            f"If they are the same, delete one: finance txn delete {tx.id}"
        )


@rule_app.command("apply")
@guarded
def rule_apply(ctx: typer.Context) -> None:
    """Apply the rules to uncategorized transactions."""
    from financeproject.ingest.rules import apply_rules_to_uncategorized

    with ledger(ctx) as s:
        placed = apply_rules_to_uncategorized(s)
        for tx, target in placed.moved:
            console.print(f"#{tx.id} {tx.date} {escape(tx.description)} → {escape(target.path)}")
        console.print(f"[green]{len(placed)} transactions categorized.[/]")
        _print_transfers(placed)


@imports_app.command("list")
@guarded
def imports_list(ctx: typer.Context, last: Annotated[int, typer.Option(help="At most this many")] = 30) -> None:
    """Imported files: when, into which account, how many transactions, and whether undone."""
    from financeproject.ingest.importer import import_views

    with ledger(ctx) as s:
        views = import_views(s, last)
    if not views:
        console.print("No imports recorded yet.")
        return
    t = table("#>", "When", "File", "Account", "Added>", "Still in>", "Edited since>", "Undone")
    for v in views:
        t.add_row(
            str(v.id), f"{v.at:%Y-%m-%d %H:%M}", escape(v.file_name), escape(v.account or "(per row)"), str(v.added),
            str(v.left), str(v.edited), f"{v.undone_at:%Y-%m-%d %H:%M}" if v.undone_at else "",
        )
    console.print(t)


@imports_app.command("undo")
@guarded
def imports_undo(ctx: typer.Context, number: Annotated[int, typer.Argument(metavar="ID")]) -> None:
    """Delete the transactions an import added (a backup is made first)."""
    from financeproject.ingest.importer import undo_import

    auto_backup(ctx)
    with ledger(ctx) as s:
        count = undo_import(s, number)
    console.print(f"[yellow]Import #{number} undone:[/] {count} transactions deleted.")


# --------------------------------------------------------------------------- prices and CPI


@price_app.command("update")
@guarded
def price_update(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="Default: the first transaction date (or 30 days ago)")] = None,
    end: Annotated[Optional[str], typer.Option(help="Default: today")] = None,
    only: Annotated[Optional[str], typer.Option(help="fx, gold, cpi, rates, groups, tefas or yahoo")] = None,
) -> None:
    """Download TCMB exchange rates, gold (Frankfurter), the CPI, the TCMB policy rate, the CPI's groups (Ministry of
    Treasury and Finance), fund prices (TEFAS) and share prices (Yahoo Finance); fills in missing days."""
    from financeproject.prices.http import make_client
    from financeproject.prices.update import SOURCES, update_all, update_range

    if only is not None:
        _check_choice(only, SOURCES, "--only")
    today = date.today()
    with ledger(ctx) as s:
        start_day, end_day = update_range(s, parse_date(start) if start else None, parse_date(end) if end else None, today)
        with make_client() as client, console.status("Downloading prices…") as progress:
            report = update_all(
                s, client, start_day, end_day, only=only, api_key=config.evds_api_key(), today=today, progress=progress.update
            )
    for line in report.messages:
        console.print(f"  {line}")
    for line in report.warnings[:20]:
        err.print(f"  [yellow]{escape(line)}[/]")
    console.print(f"[green]{report.added} new, {report.updated} updated records.[/]")


@price_app.command("add")
@guarded
def price_add(
    ctx: typer.Context,
    commodity: str,
    value: Annotated[str, typer.Argument(help="Price of one unit")],
    on: DateOption = None,
    quote: Annotated[str, typer.Option(help="Currency of the price")] = "TRY",
) -> None:
    """Enter a price by hand (fund, stock, house…). Automatic updates never overwrite it."""
    code, quote = commodity.strip().upper(), quote.strip().upper()
    with ledger(ctx) as s:
        for c in (code, quote):
            if s.get(Commodity, c) is None:
                raise FinanceError(f"Unknown commodity: {c}")
        price = amount(value)
        if price <= 0:
            raise FinanceError("The price must be positive.")
        result = upsert_price(s, code, quote, day(on), price, MANUAL)
    console.print(f"[green]{code}/{quote} {day(on)} = {money(price, 6)} ({result})[/]")


@price_app.command("list")
@guarded
def price_list(
    ctx: typer.Context,
    commodity: str,
    quote: Annotated[Optional[str], typer.Option(help="Default: TRY (USD for gold)")] = None,
    last: Annotated[int, typer.Option()] = 15,
) -> None:
    """The latest prices of a commodity."""
    code = commodity.strip().upper()
    quote_code = (quote or ("USD" if code == "XAU_G" else "TRY")).upper()
    with ledger(ctx) as s:
        rows = list(
            s.scalars(
                select(Price)
                .where(Price.commodity_code == code, Price.quote_code == quote_code)
                .order_by(Price.date.desc())
                .limit(last)
            )
        )
        t = table("Date", f"{code}/{quote_code}>", "Source")
        for p in reversed(rows):
            t.add_row(str(p.date), money(p.value, 6), p.source)
        console.print(t)
        if code == "XAU_G":
            r = load_pricebook(s).resolve("XAU_G", date.today())
            if r:
                console.print(f"Gram of gold today: {money(r.value, 2)} TRY (latest data {r.as_of})")


@app.command()
@guarded
def cpi(
    ctx: typer.Context,
    last: Annotated[int, typer.Option(help="Number of months")] = 13,
) -> None:
    """Turkish CPI (2025=100): level, monthly and annual change, source."""
    with ledger(ctx) as s:
        index = load_index(s)
        if not index:
            raise FinanceError("No CPI: run 'finance init' or 'finance price update --only cpi'.")
        mo, an = monthly_pct(index), annual_pct(index)
        t = table("Month", "Index (2025=100)>", "Monthly %>", "Annual %>")
        for m in sorted(index)[-last:]:
            t.add_row(month_label(m), money(index[m], 2), money(mo.get(m), 2), money(an.get(m), 2))
        console.print(t)
        console.print("Source: " + ", ".join(f"{k} ({v} months)" for k, v in index_sources(s).items()))


# --------------------------------------------------------------------------- reports


CpiMethodOption = Annotated[str, typer.Option(help="interpolate or monthly")]


def _price_note(book: PriceBook, code: str, at: date) -> str:
    r = book.resolve(code, at)
    if r is None:
        return "no price"
    sources = " × ".join(dict.fromkeys(SOURCE_LABELS.get(q.source, q.source) for q in r.path))
    unit = "TRY/g" if code == "XAU_G" else "TRY"
    return f"{money(r.value, 4 if code == 'USD' else 2)} {unit} · {r.as_of} · {sources}"


def _cpi_method(value: str) -> str:
    return _check_choice(value, Deflator.METHODS, "--cpi-method")


@app.command("balance-sheet")
@guarded
def balance_sheet(
    ctx: typer.Context,
    on: DateOption = None,
    owner: Annotated[Optional[str], typer.Option(help="Only this person's accounts; 'shared' = shared accounts")] = None,
    cpi_method: CpiMethodOption = "interpolate",
) -> None:
    """Personal balance sheet: assets, debts, net worth in four units, liquidity."""
    from financeproject.reports.balance_sheet import build_balance_sheet
    from financeproject.reports.context import load_market_data

    at = day(on)
    with ledger(ctx) as s:
        market = load_market_data(s, _cpi_method(cpi_method))
        bs = build_balance_sheet(s, at, owner=owner, market=market)
        title = f"Balance sheet · {at}" + (f" · {escape(owner)}" if owner else "")
        if bs.empty:
            console.print(f"[bold]{title}[/]\nNo account has a balance yet. Start with 'finance account add' and 'finance opening'.")
            return
        console.print(f"[bold]{title}[/]")

        a = table("Asset", "Unit", "Quantity>", "Price (TRY)>", "Value (TRY)>", "Liquidity", "Owner")
        for v in bs.assets:
            p = v.position
            price = "—" if v.price is None else ("" if p.commodity == "TRY" else money(v.price.value, 4))
            if v.stale:
                price += f" [yellow](stale: {v.price.as_of})[/]"
            a.add_row(
                escape(p.account),
                p.commodity,
                money(p.quantity, _decimals(s, p.commodity)),
                price,
                "[red]no price[/]" if v.value is None else money(v.value),
                TIERS.get(p.tier, ""),
                escape(p.owner or ""),
            )
        a.add_section()
        a.add_row("[bold]Total assets[/]", "", "", "", f"[bold]{money(bs.net_worth.assets)}[/]", "", "")
        console.print(a)

        if bs.liabilities:
            b = table("Liability", "Unit", "Owed>", "Value (TRY)>", "Term", "Owner")
            for v in bs.liabilities:
                p = v.position
                b.add_row(
                    escape(p.account),
                    p.commodity,
                    money(-p.quantity, _decimals(s, p.commodity)),
                    "[red]no price[/]" if v.value is None else money(-v.value),
                    TERMS[debt_term(p.kind)],
                    escape(p.owner or ""),
                )
            b.add_section()
            b.add_row("[bold]Total liabilities[/]", "", "", f"[bold]{money(bs.net_worth.liabilities)}[/]", "", "")
            console.print(b)

        nw = bs.net_worth
        u = nw.net
        conv = nw.converter
        lines = [f"[bold]TRY            {money(u.try_):>20}[/]"]
        if u.real_try is not None and market.base_month:
            note = f"in {month_label(market.base_month)} prices"
            if at < market.deflator.first_month:
                note += f"; the CPI starts in {month_label(market.deflator.first_month)}, its first month is used before that"
            elif conv.cpi_extrapolated:
                note += "; no CPI after that yet"
            lines.append(f"Real TRY       {money(u.real_try):>20}   [dim]{note}[/]")
        else:
            lines.append("Real TRY       [dim]no CPI (finance price update --only cpi)[/]")
        lines.append(
            f"USD            {money(u.usd):>20}   [dim]{_price_note(market.book, 'USD', at)}[/]"
            if u.usd is not None
            else "USD            [dim]no USD rate (finance price update)[/]"
        )
        lines.append(
            f"Grams of gold  {money(u.gold_g):>18} g   [dim]{_price_note(market.book, 'XAU_G', at)}[/]"
            if u.gold_g is not None
            else "Grams of gold  [dim]no gold price (finance price update)[/]"
        )
        console.print(Panel("\n".join(lines), title="Net worth", title_align="left", expand=False))

        liq = bs.liquidity
        t = table("Liquidity", "TRY>")
        for tier, value in liq.by_tier.items():
            t.add_row(TIERS[tier], money(value))
        t.add_section()
        t.add_row("Liquid assets (≤ 1 week)", money(liq.liquid_assets))
        t.add_row("Short-term debt", money(liq.short_term_debt))
        t.add_row("[bold]Liquid net assets[/]", f"[bold]{money(liq.liquid_net)}[/]")
        console.print(t)

        if not owner and len(bs.by_owner) > 1:
            o = table("Owner", "Net (TRY)>")
            for owner_, value in sorted(bs.by_owner.items()):
                o.add_row(escape(owner_), money(value))
            console.print(o)

        for item in nw.missing:
            err.print(f"[red]No price, left out of net worth:[/] {escape(item)} → 'finance price add' or 'finance price update'")
        for item in nw.stale:
            err.print(f"[yellow]Price older than 7 days:[/] {escape(item)}")


@app.command()
@guarded
def networth(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="Default: the first transaction date")] = None,
    end: Annotated[Optional[str], typer.Option(help="Default: today")] = None,
    frequency: Annotated[str, typer.Option(help="month, week or day")] = "month",
    owner: Annotated[Optional[str], typer.Option()] = None,
    csv_file: Annotated[Optional[Path], typer.Option("--csv", help="Also write the table as CSV")] = None,
    cpi_method: CpiMethodOption = "interpolate",
) -> None:
    """Net worth over time (TRY, real TRY, USD, grams of gold)."""
    from financeproject.reports.context import load_market_data
    from financeproject.reports.networth import networth_series

    _check_choice(frequency, FREQUENCIES, "--frequency")
    with ledger(ctx) as s:
        market = load_market_data(s, _cpi_method(cpi_method))
        frame = networth_series(
            s,
            parse_date(start) if start else None,
            parse_date(end) if end else None,
            frequency,
            owner,
            market,
        )
    if frame.empty:
        console.print("No transactions yet.")
        return
    base = f" (in {month_label(market.base_month)} prices)" if market.base_month else ""
    t = table("Date", "TRY>", f"Real TRY{base}>", "USD>", "Grams of gold>", "Assets>", "Liabilities>", "Liquid net>")
    for r in frame.itertuples(index=False):
        flag = " [red]*[/]" if r.missing_prices else ""
        t.add_row(
            f"{r.date}{flag}",
            f"[bold]{money(r.nominal_try)}[/]",
            money(r.real_try),
            money(r.usd),
            money(r.gold_g),
            money(r.assets),
            money(r.liabilities),
            money(r.liquid_net),
        )
    console.print(t)
    if frame["missing_prices"].any():
        err.print("[red]*[/] Some assets have no price; net worth is incomplete on those dates.")
    if csv_file:
        frame.to_csv(csv_file, index=False)
        console.print(f"CSV: {csv_file}")


@app.command()
@guarded
def chart(
    ctx: typer.Context,
    file: Annotated[Optional[Path], typer.Option(help="PNG path (default: networth.png in the output folder)")] = None,
    start: Annotated[Optional[str], typer.Option()] = None,
    end: Annotated[Optional[str], typer.Option()] = None,
    frequency: Annotated[str, typer.Option(help="month, week or day")] = "week",
    owner: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """Net worth chart (PNG): TRY on top, real TRY, USD and grams of gold below."""
    from financeproject.reports.chart import save_networth_chart
    from financeproject.reports.context import load_market_data
    from financeproject.reports.networth import networth_series

    _check_choice(frequency, FREQUENCIES, "--frequency")
    with ledger(ctx) as s:
        market = load_market_data(s)
        frame = networth_series(
            s, parse_date(start) if start else None, parse_date(end) if end else None, frequency, owner, market
        )
    if frame.empty:
        raise FinanceError("No transactions yet.")
    target = file or config.output_dir() / "networth.png"
    subtitle = f"{frame['date'].iloc[0]} – {frame['date'].iloc[-1]}" + (f" · {owner}" if owner else "")
    save_networth_chart(frame, target, market.base_month, subtitle)
    console.print(f"[green]Chart:[/] {target}")


# --------------------------------------------------------------------------- the web interface


@app.command()
@guarded
def ui(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(help="The port to use (another free one if it is taken)")] = 8765,
    browser: Annotated[bool, typer.Option(help="Open the browser")] = True,
    stop: Annotated[bool, typer.Option("--stop", help="Stop the running interface")] = False,
    shortcut: Annotated[bool, typer.Option("--shortcut", help="Make a desktop shortcut that opens the interface, then exit")] = False,
    lan: Annotated[
        bool, typer.Option("--lan", help="Also open it to paired phones and a wall monitor on the home network (HTTPS, port 8766)")
    ] = False,
    password: Annotated[bool, typer.Option("--password", help="Set the password phones give when they are paired, then exit")] = False,
    forget_devices: Annotated[bool, typer.Option("--forget-devices", help="Remove every paired phone and monitor, then exit")] = False,
) -> None:
    """Open the interface in your browser. It runs on this computer only, unless --lan (or Settings → Phones and
    monitor) opens it to paired devices on the home network; stop it with Ctrl+C or from Settings."""
    from financeproject.web import server
    from financeproject.web.devices import DeviceStore

    if password:
        value = typer.prompt("New password", hide_input=True, confirmation_prompt="The same again")
        DeviceStore().set_password(value)
        console.print("[green]Password saved.[/] Paired devices stay paired.")
        return
    if forget_devices:
        removed = DeviceStore().remove_all()
        console.print(f"[green]Removed {removed} paired device{'' if removed == 1 else 's'}.[/] They have to be paired again.")
        return
    if stop:
        console.print("[green]The interface was stopped.[/]" if server.stop() else "The interface was not running.")
        return
    if shortcut:
        from financeproject.web.shortcut import create_shortcut

        made = create_shortcut(ctx.obj.db_path if ctx.obj.explicit else None)
        for path in made:
            console.print(f"[green]Shortcut:[/] {escape(str(path))}")
        return
    server.serve(ctx.obj.db_path, port=port, open_browser=browser, lan=lan, echo=console.print)


# --------------------------------------------------------------------------- backup and demo


@app.command("backup")
@guarded
def backup_(
    ctx: typer.Context,
    target: Annotated[Optional[Path], typer.Option(help="Backup folder (default: backups in the data directory)")] = None,
) -> None:
    """Make a consistent copy of the ledger (SQLite backup API)."""
    path: Path = ctx.obj.db_path
    if not path.exists():
        raise FinanceError(f"No ledger at {path}")
    copy = backup(path, target or config.backup_dir())
    console.print(f"[green]Backup:[/] {copy}")


@app.command()
@guarded
def demo(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="Default: 12 months ago")] = None,
    end: Annotated[Optional[str], typer.Option(help="Default: today")] = None,
    synthetic: Annotated[bool, typer.Option(help="Offline: made-up exchange rates and gold prices")] = False,
    overwrite: Annotated[bool, typer.Option(help="Delete an existing demo ledger and build it again")] = False,
) -> None:
    """Build a separate demo ledger with a made-up household (your own ledger is not touched)."""
    from financeproject.demo import create_demo_ledger

    path: Path = ctx.obj.db_path if ctx.obj.explicit else config.demo_db_path()
    if path.exists() and not overwrite and path.resolve() != config.default_db_path().resolve():
        raise FinanceError(f"{path} already exists. Use --overwrite to build it again.")
    end_day = day(end)
    start_day = parse_date(start) if start else add_months(month_start(end_day), -12)
    with console.status("Building the demo household…") as status:
        made = create_demo_ledger(
            path, start_day, end_day, synthetic=synthetic, api_key=config.evds_api_key(), overwrite=overwrite,
            progress=status.update,
        )
    if made.warning:
        err.print(f"[yellow]{escape(made.warning)}[/]")
    summary = made.summary
    console.print(
        f"[green]Demo ledger:[/] {path}\n  {summary.start} – {summary.end}, {summary.transactions} transactions, "
        f"prices: {made.prices}\nTo look at it:\n  finance -d \"{path}\" ui\n  finance -d \"{path}\" balance-sheet\n"
        f"  finance -d \"{path}\" networth"
    )


# --------------------------------------------------------------------------- 01: categories, installments, flows, ratios


def _pct(value: float | None, decimals: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{decimals}f} %"


def _month_range(start: str | None, end: str | None, months: int, today: date) -> tuple[date, date]:
    from financeproject.core.dates import parse_month

    if months < 1:
        raise FinanceError("--months must be at least 1.")
    last = parse_month(end) if end else month_start(today)
    first = parse_month(start) if start else add_months(last, -(months - 1))
    if first > last:
        raise FinanceError("--start is after --end.")
    return first, last


def _short_month(m: date) -> str:
    from financeproject.core.dates import MONTHS_SHORT

    return f"{MONTHS_SHORT[m.month - 1]} {m:%y}"


@app.command()
@guarded
def categorize(
    ctx: typer.Context,
    min_confidence: Annotated[float, typer.Option(help="Least probability for a learned category")] = 0.8,
    dry_run: Annotated[bool, typer.Option(help="Show what would change without changing it")] = False,
    evaluate: Annotated[
        bool, typer.Option(help="Measure how well the model would have guessed the ledger so far")
    ] = False,
) -> None:
    """Categorize uncategorized transactions: the rules first, then the model learned from the ledger."""
    from financeproject.ingest import learn
    from financeproject.ingest.rules import rule_matches
    from financeproject.ingest.transfers import place_all
    from financeproject.ledger.db import UNCATEGORIZED_EXPENSE, UNCATEGORIZED_INCOME

    if not 0 < min_confidence <= 1:
        raise FinanceError("--min-confidence must be between 0 and 1.")
    with ledger(ctx) as s:
        if evaluate:
            items = learn.examples(s)
            ev = learn.evaluate(items, min_confidence)
            t = table("Measure", "Value>")
            t.add_row("Categorized simple transactions", str(len(items)))
            t.add_row(f"Guessed in date order (after the first {learn.MIN_EXAMPLES})", str(ev.examples))
            t.add_row("Right, among all guesses", _pct(ev.accuracy))
            t.add_row(f"Guesses with probability ≥ {min_confidence:g}", _pct(ev.coverage))
            t.add_row("Right, among those (what would be applied)", _pct(ev.precision))
            console.print(t)
            console.print("[dim]Each transaction was guessed from the earlier ones only, then learned (prequential evaluation).[/]")
            return
        matches = rule_matches(s)
        matched = {tx.id for tx, _, _ in matches}
        model = learn.train(s)
        suggestions = [x for x in (learn.suggest(s, model, min_confidence) if model else []) if x.transaction.id not in matched]
        if matches or suggestions:
            t = table("#>", "Date", "Description", "Amount>", "New category", "How")
            for tx, posting, rule in matches:
                t.add_row(
                    str(tx.id), str(tx.date), escape((tx.payee or tx.description)[:40]), money(posting.amount),
                    escape(rule.account.path), f"rule #{rule.rule_id}",
                )
            for x in suggestions:
                tx = x.transaction
                t.add_row(
                    str(tx.id), str(tx.date), escape((tx.payee or tx.description)[:40]), money(x.posting.amount),
                    escape(x.account.path), f"model {x.confidence:.2f}",
                )
            console.print(t)
        placed = place_all(s, [(posting, rule.account) for _, posting, rule in matches])
        suggestions = [x for x in suggestions if x.transaction.id not in placed.joined]
        learn.apply(s, suggestions)
        left = s.scalar(
            select(func.count())
            .select_from(Posting)
            .join(Account, Posting.account_id == Account.id)
            .where(Account.path.in_((UNCATEGORIZED_EXPENSE, UNCATEGORIZED_INCOME)))
        )
        if model is None:
            console.print(f"[dim]The model needs at least {learn.MIN_EXAMPLES} categorized transactions to learn from.[/]")
        changed = len(placed) + len(suggestions)
        if dry_run:
            console.print(f"[yellow]Dry run:[/] {changed} would be categorized ({len(placed)} by rules, {len(suggestions)} by the model).")
        else:
            console.print(
                f"[green]{changed} categorized[/] ({len(placed)} by rules, {len(suggestions)} by the model); "
                f"{left} still uncategorized."
            )
        _print_transfers(placed)
        if dry_run:
            s.rollback()


@app.command("installments")
@guarded
def installments_cmd(
    ctx: typer.Context,
    months: Annotated[int, typer.Option(help="How many months of the schedule to show")] = 12,
    on: DateOption = None,
) -> None:
    """Installment purchases, what falls due in the coming months, and each card's balance split."""
    from collections import defaultdict

    from financeproject.ledger.installments import not_billed, plans, schedule

    at = day(on)
    current = month_start(at)
    with ledger(ctx) as s:
        items = [p for p in plans(s) if p.transaction.date <= at]
        if not items:
            console.print(
                "No installment purchases yet. Record one with: "
                "finance expense AMOUNT CATEGORY --from CARD --installments N"
            )
            return
        t = table("Bought", "Description", "Card", "Total>", "Billed>", "Billed amount>", "Still to come>", "Last month")
        dues: dict[date, Decimal] = defaultdict(Decimal)
        for plan in items:
            parts = schedule(plan)
            billed = [i for i in parts if i.month <= current]
            done = sum((i.amount for i in billed), Decimal(0))
            for i in parts:
                if current <= i.month < add_months(current, months):
                    dues[i.month] += i.amount
            t.add_row(
                str(plan.transaction.date), escape(plan.transaction.description[:40]), escape(plan.account.path),
                money(plan.total), f"{len(billed)}/{plan.count}", money(done), money(plan.total - done),
                f"{parts[-1].month:%Y-%m}",
            )
        console.print(t)
        if dues:
            d = table("Month", "Installments due>")
            for m in sorted(dues):
                d.add_row(f"{m:%Y-%m}" + (" (this month)" if m == current else ""), money(dues[m]))
            console.print(d)
        later = not_billed(s, current, at)
        if later:
            c = table("Card", "Balance owed>", "Installments of later months>", "Rest>")
            for path, value in sorted(later.items()):
                acc = acc_mod.find_account(s, path)
                owed = -account_balance(s, acc, at).get(acc.commodity_code or "TRY", Decimal(0))
                c.add_row(escape(path), money(owed), money(value), money(owed - value))
            console.print(c)
            console.print("[dim]Rest = what the card owes apart from installments not billed yet.[/]")


@app.command("income-statement")
@guarded
def income_statement_cmd(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First month, e.g. 2026-04")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last month (default: this month)")] = None,
    months: Annotated[int, typer.Option(help="Number of months when --start is not given")] = 6,
    depth: Annotated[int, typer.Option(help="Account levels to show, e.g. 2 = Expenses:Food")] = 2,
    real: Annotated[bool, typer.Option(help="In real TRY (prices of the latest CPI month)")] = False,
    csv_file: Annotated[Optional[Path], typer.Option("--csv", help="Also write the table as CSV")] = None,
) -> None:
    """Income and expenses by category and month, net saving and savings rate."""
    import pandas as pd

    from financeproject.core.dates import month_end
    from financeproject.reports.context import load_market_data
    from financeproject.reports.income import IncomeStatement, income_statement

    today = date.today()
    first, last = _month_range(start, end, months, today)
    with ledger(ctx) as s:
        market = load_market_data(s)
        st = income_statement(s, first, last, depth, "real" if real else "try", market, end=today)
    partial = st.months and st.end < month_end(st.months[-1])
    heads = [_short_month(m) + ("*" if partial and m == st.months[-1] else "") for m in st.months]
    t = table("", *(h + ">" for h in heads), "Total>", "Per month>")
    n = len(st.months)
    records = []

    def add(label: str, by_month: dict[date, Decimal], bold: bool = False, section: str = "") -> None:
        total = sum(by_month.values(), Decimal(0))
        cells = [money(by_month.get(m), 0) if by_month.get(m) else "" for m in st.months]
        row = [escape(label), *cells, money(total, 0), money(total / n, 0)]
        t.add_row(*([f"[bold]{c}[/]" for c in row] if bold else row))
        records.append({"section": section, "row": label, **{f"{m:%Y-%m}": float(by_month.get(m, 0)) for m in st.months}, "total": float(total)})

    def totals(table_: dict[str, dict[date, Decimal]]) -> dict[date, Decimal]:
        out: dict[date, Decimal] = {}
        for by_month in table_.values():
            for m, v in by_month.items():
                out[m] = out.get(m, Decimal(0)) + v
        return out

    t.add_row("[bold]Income[/]", *[""] * (n + 2))
    for key in IncomeStatement.totals(st.income):
        add(f"  {key}", st.income[key], section="income")
    add("Total income", totals(st.income), True, "income")
    t.add_section()
    t.add_row("[bold]Expenses[/]", *[""] * (n + 2))
    for key in IncomeStatement.totals(st.expenses):
        add(f"  {key}", st.expenses[key], section="expenses")
    add("Total expenses", totals(st.expenses), True, "expenses")
    t.add_section()
    net = {m: st.net(m) for m in st.months}
    add("Net saving", net, True, "net")
    rates = [_pct(st.savings_rate(m), 0) for m in st.months]
    t.add_row("Savings rate", *rates, _pct(st.savings_rate(), 0), "")
    unit = f"real TRY, in {month_label(market.base_month)} prices" if real else "TRY"
    console.print(f"[bold]Income statement[/] · {st.start} – {st.end} · {unit}")
    console.print(t)
    if partial:
        console.print(f"[dim]* {month_label(st.months[-1])} so far (to {st.end}).[/]")
    for item in st.unvalued[:10]:
        err.print(f"[yellow]No price, left out:[/] {escape(item)}")
    if csv_file:
        pd.DataFrame(records).to_csv(csv_file, index=False)
        console.print(f"CSV: {csv_file}")


@app.command("cash-flow")
@guarded
def cash_flow_cmd(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First month, e.g. 2026-04")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last month (default: this month)")] = None,
    months: Annotated[int, typer.Option(help="Number of months when --start is not given")] = 6,
    real: Annotated[bool, typer.Option(help="In real TRY (prices of the latest CPI month)")] = False,
) -> None:
    """Where the money in the cash accounts (tier 0) came from and went, month by month."""
    from financeproject.reports.cashflow import LINES, cash_flow
    from financeproject.reports.context import load_market_data

    today = date.today()
    first, last = _month_range(start, end, months, today)
    with ledger(ctx) as s:
        market = load_market_data(s)
        flows = cash_flow(s, first, last, "real" if real else "try", market, end=today)
    if not flows:
        console.print("No months to show.")
        return
    t = table("", *(_short_month(f.month) + ">" for f in flows), "Total>")

    def add(label: str, values: list[Decimal], bold: bool = False, total: Decimal | None = None) -> None:
        cells = [escape(label), *(money(v, 0) for v in values), "" if total is None else money(total, 0)]
        t.add_row(*([f"[bold]{c}[/]" for c in cells] if bold else cells))

    add("Cash at the start", [f.beginning for f in flows], True)
    t.add_section()
    for key, label, _ in LINES:
        values = [f.line(key) for f in flows]
        if key in ("income", "expenses", "operating", "investing", "cards", "loans") or any(abs(v) >= Decimal("0.5") for v in values):
            add(("" if key == "operating" else "  ") + label, values, key == "operating", sum(values, Decimal(0)))
    values = [f.revaluation for f in flows]
    add("  Revaluation of foreign currency", values, total=sum(values, Decimal(0)))
    t.add_section()
    add("Cash at the end", [f.ending for f in flows], True)
    unit = f"real TRY, in {month_label(market.base_month)} prices" if real else "TRY"
    console.print(f"[bold]Cash flow[/] · cash, checking and foreign currency accounts · {unit}")
    console.print(t)
    console.print(
        "[dim]Card purchases leave cash when the card is paid (Card payments), not when they are made. "
        "Foreign currency held as cash is revalued at each day's exchange rate.[/]"
    )
    for f in flows:
        if f.decomposition.unvalued:
            err.print(f"[yellow]{f.month:%Y-%m}: left out (no price):[/] {', '.join(f.decomposition.unvalued)}")


@app.command()
@guarded
def sankey(
    ctx: typer.Context,
    month: Annotated[Optional[str], typer.Option(help="One month, e.g. 2026-09 (default: last month)")] = None,
    start: Annotated[Optional[str], typer.Option(help="First month of a longer period")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last month of a longer period")] = None,
    depth: Annotated[int, typer.Option(help="Account levels, e.g. 2 = Expenses:Food")] = 2,
    file: Annotated[Optional[Path], typer.Option(help="PNG path (default: in the output folder)")] = None,
) -> None:
    """Sankey diagram (PNG): income sources → budget → expense categories and savings."""
    from financeproject.core.dates import parse_month
    from financeproject.reports.context import load_market_data
    from financeproject.reports.income import IncomeStatement, income_statement
    from financeproject.reports.sankey import build, save_sankey

    today = date.today()
    if month:
        first = last = parse_month(month)
    elif start or end:
        first, last = _month_range(start, end, 1, today)
    else:
        first = last = add_months(month_start(today), -1)
    with ledger(ctx) as s:
        st = income_statement(s, first, last, depth, "try", load_market_data(s), end=today)
    data = build(IncomeStatement.totals(st.income), IncomeStatement.totals(st.expenses))
    period = month_label(first) if first == last else f"{_short_month(first)} – {_short_month(last)}"
    target = file or config.output_dir() / (
        f"sankey-{first:%Y-%m}.png" if first == last else f"sankey-{first:%Y-%m}-{last:%Y-%m}.png"
    )
    save_sankey(
        data, target, f"Where the money went · {period}",
        footnote=f"{st.start} – {st.end}. TRY on the day of each transaction"
        + ("; the smallest categories are grouped as Other." if data.grouped else "."),
    )
    console.print(f"[green]Sankey:[/] {target}")


@app.command()
@guarded
def ratios(
    ctx: typer.Context,
    on: DateOption = None,
    months: Annotated[int, typer.Option(help="Months of income and expenses to average over")] = 12,
) -> None:
    """Household financial ratios against the benchmarks of Greninger et al. (1996)."""
    from financeproject.reports.context import load_market_data
    from financeproject.reports.ratios import BELOW, DANGER, OK, household_ratios

    if months < 1:
        raise FinanceError("--months must be at least 1.")
    at = day(on)
    with ledger(ctx) as s:
        report = household_ratios(s, at, months, load_market_data(s))
    labels = {OK: "[green]✓ ok[/]", BELOW: "[yellow]• below[/]", DANGER: "[red]▲ danger[/]", None: ""}
    t = table("Ratio", "Value>", "Benchmark", "Status", "What it is")
    for r in report.ratios:
        if r.value is None:
            value = "—"
        elif r.unit == "months":
            value = f"{r.value:.1f} months"
        elif r.unit == "%":
            value = f"{r.value:.1f} %"
        else:
            value = f"{r.value:.2f} ×"
        t.add_row(r.name, value, r.benchmark, labels[r.status], escape(r.note))
    covered = f"{report.months:.1f}".removesuffix(".0")
    console.print(
        f"[bold]Household ratios[/] · income and expenses {report.first} – {report.last} ({covered} month{'' if covered == '1' else 's'}"
        f"{', all the ledger has' if report.months < months else ''}) · balances on {report.end}"
    )
    console.print(t)
    inputs = table("Input", "TRY>")
    for label, value in (
        ("Income", report.income),
        ("Expenses", report.expenses),
        ("Loan principal repaid", report.principal_repaid),
        ("Monthly expenses (incl. principal)", report.monthly_expenses),
        ("Loan payments (non-mortgage)", report.loan_payments),
        ("Mortgage payments", report.mortgage_payments),
        ("Card installments due", report.installments_due),
        ("Liquid assets", report.liquid),
        ("Investment assets", report.investments),
        ("Net worth", report.net_worth),
    ):
        inputs.add_row(label, "—" if value is None else money(value))
    console.print(inputs)
    console.print(
        "[dim]Benchmarks: Greninger et al. (1996), a Delphi study among US financial planners and educators. "
        "They are signals for a closer look, not advice.[/]"
    )


@app.command()
@guarded
def change(
    ctx: typer.Context,
    month: Annotated[Optional[str], typer.Option(help="One month, e.g. 2026-09 (default: this month so far)")] = None,
    start: Annotated[Optional[str], typer.Option(help="From the end of this day…")] = None,
    end: Annotated[Optional[str], typer.Option(help="…to the end of this day (default: today)")] = None,
    unit: Annotated[str, typer.Option(help="try, real, usd or gold")] = "try",
    top: Annotated[int, typer.Option(help="Accounts to show under income and expenses")] = 5,
) -> None:
    """Why net worth changed: income, expenses, exchange results and revaluation."""
    from financeproject.core.dates import month_end, parse_month
    from financeproject.reports.change import UNITS, networth_change
    from financeproject.reports.context import load_market_data

    _check_choice(unit, tuple(UNITS), "--unit")
    today = date.today()
    if month:
        m = parse_month(month)
        a, b = month_start(m) - timedelta(days=1), min(month_end(m), today)
    else:
        a = parse_date(start) if start else month_start(today) - timedelta(days=1)
        b = parse_date(end) if end else today
    with ledger(ctx) as s:
        market = load_market_data(s)
        d = networth_change(s, a, b, unit, market)
    decimals = 2 if unit in ("usd", "gold") else 0
    suffix = {"try": "TRY", "real": "TRY", "usd": "USD", "gold": "g"}[unit]

    def fmt(v: Decimal, sign: bool = True) -> str:
        return f"{format_amount(v, decimals, sign=sign)} {suffix}"

    t = Table(show_header=False, box=None, pad_edge=False)
    t.add_column("")
    t.add_column("", justify="right")
    t.add_row(f"[bold]Net worth on {a}[/]", f"[bold]{fmt(d.start_value, False)}[/]")
    for key, label in (("income", "Income"), ("expenses", "Expenses")):
        t.add_row(label, fmt(d.flows.get(key, Decimal(0))))
        detail = sorted(d.details.get(key, {}).items(), key=lambda kv: -abs(kv[1]))
        for path, v in detail[:top]:
            t.add_row(f"  [dim]{escape(path)}[/]", f"[dim]{fmt(v)}[/]")
        if len(detail) > top:
            rest = sum((v for _, v in detail[top:]), Decimal(0))
            t.add_row(f"  [dim]{len(detail) - top} more[/]", f"[dim]{fmt(rest)}[/]")
    saving = d.flows.get("income", Decimal(0)) + d.flows.get("expenses", Decimal(0))
    t.add_row("[bold]Net saving[/]", f"[bold]{fmt(saving)}[/]")
    shown = Decimal(1).scaleb(-decimals) / 2
    for key, label in (
        ("exchange", "Exchange results (buying and selling currency or gold)"),
        ("opening", "Opening balances (accounts added to the ledger)"),
        ("equity", "Other equity"),
        ("unvalued", "Moved to or from assets without a price"),
    ):
        if abs(d.flows.get(key, Decimal(0))) >= shown:
            t.add_row(label, fmt(d.flows[key]))
    if d.revaluation:
        t.add_row("Revaluation", fmt(d.revaluation_total))
        for commodity, v in sorted(d.revaluation.items(), key=lambda kv: -abs(kv[1])):
            name = commodity
            if commodity == "TRY" and unit == "real":
                name = "TRY (inflation)"
            t.add_row(f"  [dim]{name}[/]", f"[dim]{fmt(v)}[/]")
    t.add_row(f"[bold]Net worth on {b}[/]", f"[bold]{fmt(d.end_value, False)}[/]")
    title = {"try": "TRY", "real": f"real TRY, in {month_label(market.base_month) if market.base_month else '?'} prices",
             "usd": "US dollars", "gold": "grams of gold"}[unit]
    console.print(f"[bold]Change in net worth[/] · {title}")
    console.print(t)
    if abs(d.residual) > Decimal("0.01"):
        err.print(f"[red]The parts do not add up (difference {d.residual}); please report this.[/]")
    if d.unvalued:
        err.print(f"[yellow]Left out, no price on some days:[/] {', '.join(d.unvalued)}")


def _parts_of_worth(d) -> list[tuple[str, Decimal]]:
    """What a change in net worth is made of, in three parts: saved, prices, and the rest (accounts added)."""
    saved = d.flows.get("income", Decimal(0)) + d.flows.get("expenses", Decimal(0))
    prices = d.revaluation_total + d.flows.get("exchange", Decimal(0))
    return [("saved", saved), ("prices", prices), ("other", d.change - saved - prices)]


def _print_summary(r, top: int) -> None:
    from financeproject.reports.anomalies import WHAT, label_of, what
    from financeproject.reports.summary import AHEAD, OUTLOOK_DAYS, WEEK

    p, weekly = r.period, r.period.kind == WEEK
    noun = "week" if weekly else "month"
    title = f"The week of {p.start} – {p.last}" if weekly else f"The month of {month_label(p.start)}"
    console.print(f"[bold]{title}[/]" + (f", so far (to {p.end})" if p.partial else ""))
    t = Table(show_header=False, box=None, pad_edge=False)
    t.add_column("")
    t.add_column("", justify="right")
    t.add_column("")
    regular = r.spending - r.everyday
    t.add_row("Spent", f"[bold]{money(r.spending)}[/] TRY", f"[dim]{money(r.everyday)} everyday, {money(regular)} regular[/]")
    t.add_row("Came in", f"{money(r.income)} TRY", escape(", ".join(k.split(":", 1)[-1] for k, _ in r.income_by[:3])))
    t.add_row("Cash", f"{money(r.cash.end_value, 0)} TRY", f"[dim]from {money(r.cash.start_value, 0)}[/]")
    parts = ", ".join(f"{name} {format_amount(v, 0, sign=True)}" for name, v in _parts_of_worth(r.worth) if abs(v) >= Decimal("0.5"))
    t.add_row(
        "Net worth", f"{money(r.worth.end_value, 0)} TRY",
        f"[dim]{format_amount(r.worth.change, 0, sign=True)}{': ' + parts if parts else ''}[/]",
    )
    console.print(t)

    c = r.comparison
    if c is not None:
        what_is = "Everyday spending" if weekly else "Spending"
        more = c.difference >= 0
        prices = f", in today's prices with the CPI to {r.prices_to:%Y-%m}" if r.prices_to else ""
        console.print(
            f"\n{what_is}: [bold]{money(c.now, 0)}[/] TRY, {money(abs(c.difference), 0)} {'more' if more else 'less'} than in "
            f"an average {noun} ({money(c.average, 0)} over the last {c.count}{prices}); "
            f"{'more' if more else 'less'} than in {c.beyond} of the {c.count}."
        )
        t = table("What made the difference", f"This {noun}>", f"Average {noun}>", "Difference>", "Mostly")
        for part in c.parts[:top]:
            who = ", ".join(f"{name[:24]} {money(v, 0)}" for name, v, _ in r.behind.get(part.key, [])[:2])
            t.add_row(
                escape(part.key), money(part.now, 0), money(part.average, 0), format_amount(part.difference, 0, sign=True), escape(who)
            )
        rest = c.parts[top:]
        if rest:
            t.add_row(
                f"[dim]{len(rest)} more[/]", money(sum(x.now for x in rest), 0), money(sum(x.average for x in rest), 0),
                format_amount(sum(x.difference for x in rest), 0, sign=True), "",
            )
        console.print(t)
    if r.regular:
        console.print("[bold]Regular payments[/]")
        for x in r.regular:
            part = f" [dim]({money(x.cost)} of it interest and taxes)[/]" if x.cost != x.amount else ""
            console.print(f"  {x.on}  {escape(x.label)}  {money(x.amount)}{part}")
    if r.missing:
        console.print("[yellow]Expected by then, and not in the ledger[/]")
        for u in r.missing:
            console.print(f"  {u.on}  {escape(u.label)}  {money(u.amount)} {u.commodity} [dim]{escape(u.note)}[/]")
    if r.unusual.findings:
        console.print("[yellow]Stands out[/]")
        for f in r.unusual.findings:
            code, fields = what(f, money, _pct)
            console.print(f"  {f.on}  {escape(f.label)}  {money(f.amount)} {f.commodity}: {label_of(f).lower()}. {escape(WHAT[code].format(**fields))}")
    if r.budgets:
        tense = [line for line in r.budgets.lines if line.status != "ok"]
        if tense:
            console.print(f"[yellow]Budgets of {month_label(r.budgets.month)}, to {p.end}[/]")
            for line in tense:
                if line.status == "tight":
                    text = f"{money(line.left, 0)} left of {money(line.available, 0)}, {money(line.still_to_come, 0)} still expected"
                elif line.available < 0:
                    text = f"over by {money(-line.left, 0)}, {money(-line.available, 0)} of it from the months before"
                else:
                    text = f"over by {money(-line.left, 0)} (spent {money(line.spent, 0)} of {money(line.available, 0)})"
                console.print(f"  {escape(line.path)}: {text}")
        else:
            console.print(f"Budgets of {month_label(r.budgets.month)}, to {p.end}: all within.")
    ahead = [(u.on, u.label, u.amount * u.direction, u.commodity, u.note) for u in r.coming]
    ahead += [(k.on, f"{k.label}: card bill", Decimal(str(round(k.amount, 2))), "TRY", "so far" if k.more else "statement closed") for k in r.bills]
    console.print(f"[bold]The next {AHEAD[p.kind]} days[/]" + ("" if ahead else ": nothing expected."))
    for on, label, value, unit, note in sorted(ahead, key=lambda x: x[0]):
        console.print(f"  {on}  {escape(label)}  {format_amount(value, 2, sign=True)} {unit} [dim]{escape(note)}[/]")
    if r.outlook:
        low = r.outlook.lowest
        console.print(
            f"Cash is likely to be lowest around {low.day} in the next {OUTLOOK_DAYS} days, at about {money(low.median, 0)} TRY "
            f"(80 % range {money(low.low, 0)} – {money(low.high, 0)})."
        )
    count, value = r.uncategorized
    if count:
        console.print(f"[yellow]{count} without a category[/] ({money(value)} TRY): finance categorize")
    for account, last in r.unread:
        console.print(f"[yellow]Read only to {last}:[/] the statements of {escape(account)}; what came after is missing here.")
    for note in r.notes:
        console.print(f"[dim]{escape(str(note))}[/]")


@app.command()
@guarded
def week(
    ctx: typer.Context,
    on: Annotated[Optional[str], typer.Argument(metavar="[DATE]", help="Any day of the week (default: the last week that is over)")] = None,
    top: Annotated[int, typer.Option(help="Categories to show under what made the difference")] = 6,
) -> None:
    """A week in a few figures: spending against an average week, what stands out, what comes next."""
    from financeproject.reports.summary import WEEK, last_whole, period_of, summary

    today = date.today()
    period = period_of(WEEK, day(on), today) if on else last_whole(WEEK, today)
    with ledger(ctx) as s:
        _print_summary(summary(s, period), max(top, 1))


@app.command()
@guarded
def month(
    ctx: typer.Context,
    which: Annotated[Optional[str], typer.Argument(metavar="[YYYY-MM]", help="The month (default: the last one that is over)")] = None,
    top: Annotated[int, typer.Option(help="Categories to show under what made the difference")] = 6,
) -> None:
    """A month in a few figures: spending against an average month, what stands out, what comes next."""
    from financeproject.core.dates import parse_month
    from financeproject.reports.summary import MONTH, last_whole, period_of, summary

    today = date.today()
    period = period_of(MONTH, parse_month(which), today) if which else last_whole(MONTH, today)
    with ledger(ctx) as s:
        _print_summary(summary(s, period), max(top, 1))


@app.command("recurring")
@guarded
def recurring_cmd(
    ctx: typer.Context,
    all_: Annotated[bool, typer.Option("--all", help="Also show series that seem to have stopped")] = False,
    on: Annotated[Optional[str], typer.Option("--date", help="Judge the status as of this day (default: today)")] = None,
) -> None:
    """Recurring payments and income found in the ledger: subscriptions, bills, rent, salary."""
    from financeproject.core.recurring import ACTIVE, LATE, STOPPED
    from financeproject.reports.recurring import recurring

    today = day(on)
    with ledger(ctx) as s:
        series = recurring(s)
    shown = [x for x in series if all_ or x.status(today) != STOPPED]
    if not shown:
        console.print("No recurring payments found yet (a monthly series needs at least three payments).")
        return
    labels = {ACTIVE: "active", LATE: "[yellow]late[/]", STOPPED: "[dim]stopped?[/]"}
    t = table("", "Payee", "Category", "Every", "Amount>", "Times>", "Last", "Next", "Status")
    for x in shown:
        t.add_row(
            "in" if x.direction > 0 else "out",
            escape(x.label[:32]),
            escape(x.category),
            x.period.name,
            ("" if x.fixed else "≈ ") + f"{money(x.typical)} {x.commodity}",
            str(len(x.occurrences)),
            str(x.last.on),
            str(x.next_due),
            labels[x.status(today)],
        )
    console.print(t)
    monthly: dict[str, Decimal] = {}
    for x in shown:
        if x.direction < 0 and x.status(today) != STOPPED:
            monthly[x.commodity] = monthly.get(x.commodity, Decimal(0)) + x.typical * Decimal(30.44 / x.period.days)
    if monthly:
        total = " + ".join(f"{money(v, 0)} {c}" for c, v in sorted(monthly.items()))
        console.print(f"Recurring payments come to about {total} a month. [dim]≈ = the amount varies.[/]")


@app.command()
@guarded
def upcoming(
    ctx: typer.Context,
    days: Annotated[int, typer.Option(help="How many days ahead")] = 30,
    on: Annotated[Optional[str], typer.Option("--date", help="Look ahead from this day (default: today)")] = None,
) -> None:
    """Payments expected in the coming days: recurring payments, card and loan installments."""
    from financeproject.reports.recurring import upcoming as expected

    today = day(on)
    with ledger(ctx) as s:
        items = expected(s, today, days)
    if not items:
        console.print("Nothing expected (no recurring payments, installments or loans found).")
        return
    t = table("Date", "What", "In>", "Out>", "Unit", "Note")
    totals: dict[tuple[str, int], Decimal] = {}
    for u in items:
        when = f"{u.on:%Y-%m}" if u.kind == "installments" else str(u.on)
        if u.note == "overdue":
            when = f"[yellow]{when}[/]"
        totals[(u.commodity, u.direction)] = totals.get((u.commodity, u.direction), Decimal(0)) + u.amount
        t.add_row(
            when, escape(u.label[:40]), money(u.amount) if u.direction > 0 else "", money(u.amount) if u.direction < 0 else "",
            u.commodity, escape(u.note),
        )
    t.add_section()
    for commodity in sorted({c for c, _ in totals}):
        t.add_row(
            "[bold]Total[/]", "", f"[bold]{money(totals.get((commodity, 1), Decimal(0)))}[/]",
            f"[bold]{money(totals.get((commodity, -1), Decimal(0)))}[/]", commodity, "",
        )
    console.print(f"[bold]Expected[/] · {today} – {today + timedelta(days=days)}")
    console.print(t)


# --------------------------------------------------------------------------- 02: loans and debts


def _percent(text: str, option: str) -> Decimal:
    """'3.49' or '3,49' (per cent) → 0.0349."""
    value = parse_decimal(text)
    if value < 0:
        raise FinanceError(f"{option} cannot be negative.")
    return value / 100


def _rate(value: Decimal | float | None, decimals: int = 2) -> str:
    return "—" if value is None else f"{float(value) * 100:.{decimals}f} %"


def _assignments(items: list[str] | None, option: str, parse) -> dict[str, Decimal]:
    """['Borrowed=1000', …] → {'Borrowed': Decimal('1000')}."""
    out: dict[str, Decimal] = {}
    for item in items or []:
        name, sep, value = item.rpartition("=")
        if not sep or not name.strip() or not value.strip():
            raise FinanceError(f"{option} takes ACCOUNT=VALUE, for example {option} 'Borrowed=1000'.")
        out[name.strip()] = parse(value)
    return out


def _print_loan(loan, inferred: bool = False) -> None:
    from financeproject.ledger.loans import cost_rate, plan, terms_of

    items = plan(loan)
    terms = terms_of(loan)
    how = "worked out from the installment" if inferred else "contractual"
    taxes = f"; with KKDF {_rate(loan.kkdf, 0)} and BSMV {_rate(loan.bsmv, 0)} of the interest, {_rate(terms.gross_rate, 3)}"
    console.print(
        f"[green]{escape(loan.name)}[/] ({escape(loan.account.path)}): {money(loan.principal)} at "
        f"{_rate(loan.monthly_rate, 3)} a month ({how}){taxes if loan.kkdf or loan.bsmv else ''}"
    )
    if loan.method == "annuity":
        console.print(
            f"{loan.count} installments of {money(items[0].payment)} from {loan.first_due} to {items[-1].due} "
            f"(the last {money(items[-1].payment)})"
        )
    else:
        console.print(
            f"{loan.count} installments from {money(items[0].payment)} down to {money(items[-1].payment)}, "
            f"{loan.first_due} to {items[-1].due}"
        )
    total = sum((i.payment for i in items), Decimal(0))
    console.print(
        f"Paid back in all: {money(total + loan.fees)} = principal {money(loan.principal)} + interest "
        f"{money(sum((i.interest for i in items), Decimal(0)))} + taxes {money(sum((i.taxes for i in items), Decimal(0)))}"
        + (f" + fees {money(loan.fees)}" if loan.fees else "")
    )
    console.print(f"Annual cost rate (yıllık maliyet oranı): [bold]{_rate(cost_rate(loan))}[/]")
    if loan.start_number > 1:
        console.print(f"Installments 1–{loan.start_number - 1} count as paid before the ledger.")


@loan_app.command("add")
@guarded
def loan_add(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="A short name, e.g. 'Car loan'")],
    account: Annotated[str, typer.Argument(help="Its liability account, e.g. 'Liabilities:Loans:Car' (created if new)")],
    principal: Annotated[str, typer.Option(help="The amount borrowed")],
    count: Annotated[int, typer.Option(help="Number of monthly installments")],
    first_due: Annotated[str, typer.Option(help="Date of the first installment; the others fall on the same day of each month")],
    rate: Annotated[Optional[str], typer.Option(help="Contractual interest rate a month, per cent (e.g. 3.49)")] = None,
    installment: Annotated[
        Optional[str], typer.Option(help="Instead of --rate: the installment on your papers; the rate is worked out from it")
    ] = None,
    method: Annotated[str, typer.Option(help="annuity (equal installments) or equal-principal")] = "annuity",
    kkdf: Annotated[
        Optional[str], typer.Option(help="KKDF, per cent of the interest (default: 15 for consumer and vehicle loans, else 0)")
    ] = None,
    bsmv: Annotated[
        Optional[str], typer.Option(help="BSMV, per cent of the interest (default: 15 for consumer and vehicle loans, else 0)")
    ] = None,
    fees: Annotated[str, typer.Option(help="Paid when the loan was taken (file fee, insurance); part of the annual cost rate")] = "0",
    disbursed: Annotated[Optional[str], typer.Option(help="Day the loan was paid out (default: a month before the first installment)")] = None,
    reference: Annotated[
        Optional[str],
        typer.Option(help="The bank's number for the loan as statements show it: their installment lines are then split"),
    ] = None,
    paid_into: Annotated[Optional[str], typer.Option(help="A new loan: book the payout into this account")] = None,
    opening_on: Annotated[
        Optional[str], typer.Option(help="A loan from before the ledger: installments due by this day count as paid")
    ] = None,
    owed: Annotated[Optional[str], typer.Option(help="With --opening-on: the principal owed that day (default: from the plan)")] = None,
    kind: Annotated[str, typer.Option(help="Kind of a new account: consumer_loan, vehicle_loan, mortgage, other_debt, personal_debt")] = "consumer_loan",
    interest_account: Annotated[str, typer.Option(help="Expense account for the interest")] = "Expenses:Interest and Fees",
    tax_account: Annotated[Optional[str], typer.Option(help="Expense account for KKDF and BSMV (default: with the interest)")] = None,
) -> None:
    """Record a loan's terms; shows its payment plan and annual cost rate.

    The balance comes from --paid-into (a new loan), --opening-on (a loan taken
    before the ledger) or the account's own transactions. Rates are as on the
    contract: the monthly interest rate without KKDF and BSMV.
    """
    from financeproject.core.loans import ANNUITY, EQUAL_PRINCIPAL
    from financeproject.ledger.loans import LOAN_KINDS, define_loan

    methods = {"annuity": ANNUITY, "equal-principal": EQUAL_PRINCIPAL}
    _check_choice(method, tuple(methods), "--method")
    _check_choice(kind, LOAN_KINDS, "--kind")
    if (rate is None) == (installment is None):
        raise FinanceError("Give either the monthly interest rate (--rate) or the installment (--installment).")
    if owed is not None and opening_on is None:
        raise FinanceError("--owed needs --opening-on.")
    if count < 1:
        raise FinanceError("--count must be at least 1.")
    if installment is not None and method != "annuity":
        raise FinanceError("--installment works with equal installments (annuity); give --rate for equal principal.")
    with ledger(ctx) as s:
        loan, created, _ = define_loan(
            s,
            name,
            account,
            principal=amount(principal),
            count=count,
            first_due=parse_date(first_due),
            monthly_rate=_percent(rate, "--rate") if rate is not None else None,
            installment=amount(installment) if installment is not None else None,
            method=methods[method],
            kkdf=_percent(kkdf, "--kkdf") if kkdf is not None else None,
            bsmv=_percent(bsmv, "--bsmv") if bsmv is not None else None,
            kind=kind,
            disbursed=parse_date(disbursed) if disbursed else None,
            fees=amount(fees),
            reference=reference,
            interest_account=interest_account,
            tax_account=tax_account,
            disburse_to=paid_into,
            opening_on=parse_date(opening_on) if opening_on else None,
            opening_owed=amount(owed) if owed is not None else None,
        )
        if created is not None:
            console.print(f"Account created: {escape(created.path)} ({kind})")
        _print_loan(loan, inferred=installment is not None)


@loan_app.command("list")
@guarded
def loan_list(ctx: typer.Context, on: DateOption = None) -> None:
    """The loans: what they owe, what they cost, what is left to pay."""
    from financeproject.ledger.loans import all_loans, cost_rate, loan_state

    at = day(on)
    with ledger(ctx) as s:
        loans = all_loans(s)
        if not loans:
            console.print(
                "No loans yet. Add one with: finance loan add NAME ACCOUNT --principal … --rate … --count … --first-due …"
            )
            return
        t = table("Loan", "Account", "Owed>", "Rate a month>", "Cost a year>", "Paid>", "Next due", "Next>", "Left to pay>", "Last")
        replanned = False
        for loan in loans:
            st = loan_state(s, loan, at)
            nxt = st.next
            replanned |= st.replanned
            due = "—" if nxt is None else (f"[yellow]{nxt.due} overdue[/]" if nxt.due < at else str(nxt.due))
            t.add_row(
                escape(loan.name), escape(loan.account.path), money(st.owed), _rate(loan.monthly_rate, 3), _rate(cost_rate(loan)),
                f"{st.paid}/{loan.count}", due, money(nxt.payment) if nxt else "—",
                money(st.still_to_pay) + (" *" if st.replanned else ""), str(st.last_due or "—"),
            )
        console.print(f"[bold]Loans[/] · {at}")
        console.print(t)
        console.print("[dim]Rate a month: contractual, without KKDF and BSMV. Cost a year: the annual cost rate of the terms.[/]")
        if replanned:
            console.print(
                "[dim]* The ledger's balance differs from the plan (an early repayment, or other terms): "
                "the installments left are worked out from the balance.[/]"
            )


@loan_app.command("schedule")
@guarded
def loan_schedule(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The loan's name or account")],
    csv_file: Annotated[Optional[Path], typer.Option("--csv", help="Also write the plan to this CSV file")] = None,
) -> None:
    """A loan's payment plan, with the installments paid so far."""
    import csv

    from financeproject.ledger.loans import get_loan, plan

    today = day(None)
    with ledger(ctx) as s:
        loan = get_loan(s, name)
        items = plan(loan)
        paid = {p.number: p.transaction.date for p in loan.payments if p.number is not None}
        t = table("#>", "Due", "Installment>", "Principal>", "Interest>", "KKDF>", "BSMV>", "Owed after>", "")
        for i in items:
            if i.number in paid:
                status = f"paid {paid[i.number]}"
            elif i.number < loan.start_number:
                status = "before the ledger"
            elif i.due < today:
                status = "[yellow]overdue[/]"
            else:
                status = ""
            t.add_row(
                str(i.number), str(i.due), money(i.payment), money(i.principal), money(i.interest), money(i.kkdf),
                money(i.bsmv), money(i.balance), status,
            )
        t.add_section()

        def total(attr: str) -> str:
            return f"[bold]{money(sum((getattr(i, attr) for i in items), Decimal(0)))}[/]"

        t.add_row("", "[bold]Total[/]", total("payment"), total("principal"), total("interest"), total("kkdf"), total("bsmv"), "", "")
        _print_loan(loan)
        console.print(t)
        if csv_file is not None:
            with csv_file.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["number", "due", "installment", "principal", "interest", "kkdf", "bsmv", "owed_after", "paid_on"])
                for i in items:
                    w.writerow([i.number, i.due, i.payment, i.principal, i.interest, i.kkdf, i.bsmv, i.balance, paid.get(i.number, "")])
            console.print(f"Written: {csv_file}")


@loan_app.command("pay")
@guarded
def loan_pay(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The loan's name or account")],
    from_: Annotated[str, typer.Option("--from", help="Account paid from")],
    value: Annotated[Optional[str], typer.Option("--amount", help="Default: the planned installment")] = None,
    number: Annotated[Optional[int], typer.Option(help="The installment paid (default: the next unpaid one)")] = None,
    extra: Annotated[bool, typer.Option(help="An early repayment outside the installments: all of it lowers the principal")] = False,
    on: DateOption = None,
) -> None:
    """Pay a loan: the next installment as planned, another amount, or an early repayment."""
    from financeproject.ledger.loans import get_loan, record_payment

    if extra and number is not None:
        raise FinanceError("--extra is a payment outside the installments; leave out --number.")
    with ledger(ctx) as s:
        loan = get_loan(s, name)
        tx = record_payment(s, loan, day(on), from_, amount(value) if value else None, number, extra=extra)
        principal = sum((p.amount for p in tx.postings if p.account_id == loan.account_id), Decimal(0))
        paid = -sum((p.amount for p in tx.postings if p.amount < 0), Decimal(0))
        console.print(
            f"[green]#{tx.id}[/] {tx.date} {escape(tx.description)}: {money(paid)} = principal {money(principal)} + "
            f"interest and taxes {money(paid - principal)}"
        )


@loan_app.command("delete")
@guarded
def loan_delete(ctx: typer.Context, name: Annotated[str, typer.Argument(help="The loan's name or account")]) -> None:
    """Forget a loan's terms; its account and transactions stay."""
    from financeproject.ledger.loans import delete_loan, get_loan

    with ledger(ctx) as s:
        loan = get_loan(s, name)
        label = loan.name
        delete_loan(s, loan)
    console.print(f"Loan terms deleted: {escape(label)} (the account and its transactions are kept)")


@app.command()
@guarded
def apr(
    principal: Annotated[str, typer.Option("--amount", help="The credit you receive")],
    count: Annotated[int, typer.Option(help="Number of monthly installments")],
    installment: Annotated[Optional[str], typer.Option(help="The installment offered")] = None,
    last: Annotated[Optional[str], typer.Option(help="With --installment: a last installment that differs")] = None,
    rate: Annotated[Optional[str], typer.Option(help="Instead of --installment: the interest rate a month, per cent")] = None,
    kkdf: Annotated[str, typer.Option(help="With --rate: KKDF, per cent of the interest")] = "15",
    bsmv: Annotated[str, typer.Option(help="With --rate: BSMV, per cent of the interest")] = "15",
    method: Annotated[str, typer.Option(help="With --rate: annuity or equal-principal")] = "annuity",
    fees: Annotated[str, typer.Option(help="Paid at the start: file fee, insurance, account fee")] = "0",
    first_in: Annotated[int, typer.Option(help="Months until the first installment")] = 1,
) -> None:
    """The cost of a credit offer: its annual cost rate (yıllık maliyet oranı).

    The rate at which the credit received equals the installments and fees
    paid, all discounted to the same day (Directive 2008/48/EC Annex I; the
    Turkish consumer credit regulation uses the same formula).
    """
    from datetime import date as date_

    from financeproject.core.loans import (
        ANNUITY,
        EQUAL_PRINCIPAL,
        LoanTerms,
        offer_cost_rate,
        schedule,
    )

    if count < 1 or first_in < 0:
        raise FinanceError("--count must be at least 1 and --first-in at least 0.")
    if (rate is None) == (installment is None):
        raise FinanceError("Give either the installment (--installment) or the monthly interest rate (--rate).")
    p = amount(principal)
    if installment is not None:
        payments = [amount(installment)] * count
        if last is not None:
            payments[-1] = amount(last)
        how = f"{count} installments of {money(payments[0])}" + (f" (the last {money(payments[-1])})" if last else "")
    else:
        if last is not None:
            raise FinanceError("--last goes with --installment.")
        methods = {"annuity": ANNUITY, "equal-principal": EQUAL_PRINCIPAL}
        _check_choice(method, tuple(methods), "--method")
        try:
            terms = LoanTerms(p, _percent(rate, "--rate"), count, date_(2001, 1, 1), methods[method], _percent(kkdf, "--kkdf"), _percent(bsmv, "--bsmv"))
        except ValueError as exc:
            raise FinanceError(str(exc)) from exc
        payments = [i.payment for i in schedule(terms)]
        how = (
            f"{count} installments at {_rate(terms.monthly_rate, 3)} a month with KKDF {_rate(terms.kkdf, 0)} and BSMV "
            f"{_rate(terms.bsmv, 0)}: {money(payments[0])}" + (f" … {money(payments[-1])}" if payments[-1] != payments[0] else " each")
        )
    fee = amount(fees)
    try:
        x = offer_cost_rate(p, payments, fee, first_in)
    except ValueError as exc:
        raise FinanceError(str(exc)) from exc
    total = sum(payments, Decimal(0)) + fee
    monthly = (1 + x) ** (1 / 12) - 1
    console.print(f"Credit {money(p)}; {how}, the first in {first_in} month{'s' if first_in != 1 else ''}" + (f"; fees {money(fee)}" if fee else ""))
    console.print(f"Paid back in all: {money(total)} (cost {money(total - p)})")
    console.print(f"Annual cost rate (yıllık maliyet oranı): [bold]{_rate(x)}[/]")
    console.print(f"Cost a month: {_rate(monthly, 3)}; a year {_rate(monthly * 12)} simple (× 12), {_rate(x)} compounded")


@app.command("cash-or-installments")
@guarded
def cash_or_installments_cmd(
    ctx: typer.Context,
    cash: Annotated[str, typer.Option(help="The price if you pay now")],
    installment: Annotated[str, typer.Option(help="One installment")],
    count: Annotated[int, typer.Option(help="Number of installments")],
    first_in: Annotated[int, typer.Option(help="Months until the first installment (0: the first is paid now)")] = 1,
    rate: Annotated[Optional[str], typer.Option(help="What your money earns meanwhile, per cent a month (e.g. a deposit after tax)")] = None,
    annual_rate: Annotated[Optional[str], typer.Option(help="The same, per cent a year")] = None,
) -> None:
    """Pay cash or in installments? Compares them in today's money.

    The installments are discounted at what the money earns while it stays
    with you (--rate or --annual-rate). Without either, at the CPI's inflation
    over the last twelve months: a comparison in real terms.
    """
    from financeproject.core.loans import (
        cash_or_installments,
        effective_annual,
        monthly_from_annual,
    )
    from financeproject.reports.debt import trailing_inflation

    if rate is not None and annual_rate is not None:
        raise FinanceError("Give --rate or --annual-rate, not both.")
    if rate is not None:
        monthly, source = float(_percent(rate, "--rate")), "given"
    elif annual_rate is not None:
        monthly, source = monthly_from_annual(float(_percent(annual_rate, "--annual-rate"))), "given"
    else:
        with ledger(ctx) as s:
            expected = trailing_inflation(s)
        if expected is None:
            raise FinanceError("No CPI in the ledger: give what your money earns with --rate or --annual-rate (or run 'finance cpi').")
        monthly, source = monthly_from_annual(expected.rate), f"inflation, {expected.source}"
    try:
        r = cash_or_installments(amount(cash), amount(installment), count, monthly, first_in)
    except ValueError as exc:
        raise FinanceError(str(exc)) from exc
    when = "the first now" if first_in == 0 else f"the first in {first_in} month{'s' if first_in != 1 else ''}"
    console.print(f"Cash {money(r.cash_price)} now, or {count} × {money(r.installment)} = {money(r.total)}, {when}.")
    if r.implied_rate > 1e-9:
        console.print(
            f"The installments charge {_rate(r.implied_rate)} a month ({_rate(effective_annual(r.implied_rate))} a year) over the cash price."
        )
    elif r.implied_rate < -1e-9:
        console.print(f"The installments come to less than the cash price: a discount of {_rate(-r.implied_rate)} a month.")
    else:
        console.print("The installments add up to the cash price: no interest.")
    console.print(f"Money kept meanwhile: {_rate(monthly)} a month ({_rate(effective_annual(monthly))} a year; {source}).")
    verdict = "the installments are cheaper" if r.installments_win else "cash is cheaper"
    gap = abs(Decimal(repr(r.advantage))).quantize(Decimal("0.01"))
    console.print(
        f"In today's money the installments cost {money(r.present_value)}: {money(gap)} "
        f"{'less' if r.installments_win else 'more'} than cash → [bold]{verdict}[/]."
    )


@app.command()
@guarded
def payoff(
    ctx: typer.Context,
    budget: Annotated[str, typer.Option(help="What you can pay towards debts each month")],
    rate: Annotated[
        Optional[list[str]], typer.Option(help="ACCOUNT=PER-CENT-A-MONTH for a debt that is not a loan (repeatable)")
    ] = None,
    minimum: Annotated[Optional[list[str]], typer.Option(help="ACCOUNT=AMOUNT: that debt's least monthly payment (repeatable)")] = None,
    on: DateOption = None,
) -> None:
    """Plan paying off debts: highest rate first (avalanche) or smallest debt first (snowball).

    Takes the loans defined in the ledger (their rate with taxes, their
    installment as the least payment) and the debts named with --rate or
    --minimum. Every month each debt gets its least payment and the rest of the
    budget goes to one debt at a time; a debt paid off frees its payment for the
    next. Early repayment fees are not counted.
    """
    from financeproject.core.loans import AVALANCHE, LEAST, SNOWBALL
    from financeproject.core.loans import payoff as simulate
    from financeproject.reports.debt import payoff_debts

    b = amount(budget)
    at = day(on)
    with ledger(ctx) as s:
        debts = payoff_debts(
            s, at, _assignments(rate, "--rate", lambda v: _percent(v, "--rate")), _assignments(minimum, "--minimum", amount)
        )
    if not debts:
        raise FinanceError("No debts to plan: define loans with 'finance loan add', or name debts with --rate/--minimum.")
    least = sum((d.minimum for d in debts), Decimal(0))
    if b < least:
        raise FinanceError(f"The budget {money(b)} does not cover the least payments, {money(least)} a month.")
    t = table("Debt", "Owed>", "Rate a month>", "Least payment>")
    for d in debts:
        t.add_row(escape(d.name), money(d.balance), _rate(d.monthly_rate, 3), money(d.minimum))
    console.print(f"[bold]Debts[/] · {at} · rates include KKDF and BSMV")
    console.print(t)
    plans = [("As now: least payments only", simulate(debts, least, LEAST))]
    plans += [
        ("Avalanche: highest rate first", simulate(debts, b, AVALANCHE)),
        ("Snowball: smallest debt first", simulate(debts, b, SNOWBALL)),
    ]
    p = table("Plan", "Debt-free in>", "Interest and taxes>", "Order (month paid off)")
    for label, result in plans:
        months = f"{result.months} months" if result.feasible else "never"
        order = ", ".join(f"{escape(n)} ({result.paid_off[n]})" for n in result.order)
        p.add_row(label, months, money(result.interest) if result.feasible else "—", order)
    console.print(f"[bold]Budget[/] {money(b)} a month: least payments {money(least)} + extra {money(b - least)}")
    console.print(p)
    avalanche, snowball = plans[-2][1], plans[-1][1]
    if avalanche.feasible and snowball.feasible:
        saving = snowball.interest - avalanche.interest
        if saving > 0:
            console.print(f"Avalanche saves {money(saving)} in interest; snowball clears a first debt sooner, which helps some people keep going.")
        else:
            console.print("Both orders cost the same here.")
    console.print("[dim]Interest is charged monthly on what is owed; extra payments lower the principal at no fee.[/]")


@app.command()
@guarded
def debt(
    ctx: typer.Context,
    on: DateOption = None,
    inflation: Annotated[
        Optional[str], typer.Option(help="Expected inflation, per cent a year (default: the CPI's last twelve months)")
    ] = None,
) -> None:
    """Every debt: what is owed, what it costs, and what the installments left are worth after inflation."""
    from financeproject.reports.debt import debt_report

    at = day(on)
    with ledger(ctx) as s:
        report = debt_report(s, at, float(_percent(inflation, "--inflation")) if inflation is not None else None)
    if not report.lines:
        console.print(f"No debts on {at}.")
        return
    t = table("Debt", "Owed>", "Rate a month>", "Cost a year>", "Real a year>", "Next", "Left to pay>", "In today's money>", "Last")
    for line in report.lines:
        st = line.state
        unit = "" if line.commodity == "TRY" else f" {line.commodity}"
        if st is None:
            t.add_row(escape(line.account), money(line.owed) + unit, "—", "—", "—", "—", "—", "—", "")
            continue
        nxt = f"{st.next.due} {money(st.next.payment)}" if st.next else "—"
        t.add_row(
            escape(st.loan.name), money(line.owed) + unit, _rate(st.loan.monthly_rate, 3), _rate(line.cost_rate),
            _rate(line.real_rate), nxt, money(st.still_to_pay) + (" *" if st.replanned else ""),
            money(line.today_value) if line.today_value is not None else "—", str(st.last_due or "—"),
        )
    t.add_section()
    t.add_row(
        "[bold]Total (TRY)[/]", f"[bold]{money(report.owed)}[/]", "", "", "", "", f"[bold]{money(report.still_to_pay)}[/]",
        f"[bold]{money(report.today_value)}[/]" if report.today_value is not None else "—", "",
    )
    infl = f"inflation {_rate(report.inflation.rate, 1)} a year ({report.inflation.source})" if report.inflation else "no inflation figure"
    console.print(f"[bold]Debts[/] · {at} · {infl}")
    console.print(t)
    for line in report.lines:
        if line.later_installments:
            console.print(
                f"{escape(line.account)}: {money(line.later_installments)} of the {money(line.owed)} owed are installments "
                "billed in later months."
            )
    if report.inflation and report.today_value is not None and report.still_to_pay:
        console.print(
            f"Inflation lightens the loans: {money(report.still_to_pay)} still to pay is worth {money(report.today_value)} in today's money."
        )
    console.print(
        "[dim]Rate a month: contractual, without KKDF and BSMV. Cost a year: annual cost rate of the terms. "
        "Real a year: interest and taxes compounded, after inflation.[/]"
    )


# --------------------------------------------------------------------------- 03: investments

PortfolioOption = Annotated[
    Optional[list[str]],
    typer.Option(
        "--account",
        help="Accounts of the portfolio: a path and everything under it, or a name (repeatable). "
        "Default: every fund, stock, gold and foreign currency account",
    ),
]


def _unit_amount(value: float, unit: str) -> str:
    return money(value, 3 if unit.startswith("gold") else 2)


def _print_accounts(paths: tuple[str, ...]) -> None:
    shown = ", ".join(escape(p) for p in paths[:6]) + (f" and {len(paths) - 6} more" if len(paths) > 6 else "")
    console.print(f"[dim]Accounts: {shown}[/]")


@app.command()
@guarded
def returns(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First day (default: the portfolio's first transaction)")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last day (default: today)")] = None,
    account: PortfolioOption = None,
) -> None:
    """Returns of the investments: time-weighted and money-weighted, in TRY, real TRY, US dollars and gold."""
    from financeproject.reports.investments import UNITS, returns_report

    with ledger(ctx) as s:
        report = returns_report(s, parse_date(start) if start else None, parse_date(end) if end else None, account)
    console.print(f"[bold]Investments[/] · {report.start} – {report.end} ({report.days} days)")
    _print_accounts(report.accounts)
    t = table("Unit", "Start>", "Money in>", "Money out>", "End>", "Gain>", "Time-weighted>", "a year>", "Money-weighted a year>")
    for r in report.units:
        label = r.name
        if r.name == "real TRY" and report.base_month:
            label = f"real TRY ({report.base_month:%Y-%m} prices)"
        t.add_row(
            label, _unit_amount(r.start_value, r.name), _unit_amount(r.inflows, r.name), _unit_amount(r.outflows, r.name),
            _unit_amount(r.end_value, r.name), _unit_amount(r.gain, r.name), _pct(r.twr, 2), _pct(r.twr_year, 2),
            _pct(r.money_weighted, 2),
        )
    console.print(t)
    if report.by_account:
        t = table("Account (TRY)", "Start>", "Money in>", "Money out>", "End>", "Gain>", "Time-weighted>", "a year>", "Money-weighted a year>")
        for r in report.by_account:
            t.add_row(
                escape(r.name), money(r.start_value), money(r.inflows), money(r.outflows), money(r.end_value), money(r.gain),
                _pct(r.twr, 2), _pct(r.twr_year, 2), _pct(r.money_weighted, 2),
            )
        console.print(t)
    missing = [u for u in UNITS if u not in {r.name for r in report.units}]
    if missing:
        console.print(f"[yellow]Not shown: {', '.join(missing)} (no price for every day; run 'finance price update').[/]")
    if report.cash:
        console.print(
            f"Cash over the same days (TRY at the TCMB policy rate, before tax): {_pct(report.cash.total, 2)}"
            f" ({_pct(report.cash.year, 2)} a year)"
        )
    if report.days < 365:
        console.print("[dim]'a year' extends a period shorter than a year; read it with care.[/]")
    if report.cpi_extrapolated:
        console.print("[dim]Real TRY: the CPI after its last published month is not known yet; prices are held at that month's level.[/]")
    console.print(
        "[dim]Time-weighted: what the investments earned, whatever was added or taken out (Portfolio Performance's "
        "TTWROR). Money-weighted: the yearly rate earned on the money put in (XIRR).[/]"
    )


def _verdict(b) -> str:
    if b.kupiec_p < 0.05:
        return "too many exceptions" if b.exceptions > b.expected else "too few exceptions"
    if b.independence_p is not None and b.independence_p < 0.05:
        return "exceptions cluster"
    return "fits"


@app.command()
@guarded
def risk(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First day (default: the portfolio's first transaction)")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last day (default: today)")] = None,
    account: PortfolioOption = None,
    window: Annotated[int, typer.Option(help="Days of history behind each day's value at risk in the backtest")] = 250,
) -> None:
    """Risk of the investments: volatility, largest fall, value at risk (with a backtest) and correlations."""
    from financeproject.reports.investments import risk_report

    if window < 20:
        raise FinanceError("--window must be at least 20 days.")
    with ledger(ctx) as s:
        report = risk_report(s, parse_date(start) if start else None, parse_date(end) if end else None, account, window=window)
    days = len(report.returns)
    console.print(f"[bold]Risk[/] · {report.start} – {report.end} · {days} market days · value {money(report.value)} TRY")
    _print_accounts(report.accounts)
    if days < 20:
        console.print(f"[yellow]Only {days} market days: too few for risk figures.[/]")
        return
    console.print(f"Volatility a year: {_pct(report.volatility, 1)}")
    dd = report.drawdown
    if dd is None:
        console.print("Largest fall: none, the portfolio never fell below an earlier peak.")
    else:
        back = f"back on {dd.recovered}" if dd.recovered else "not back yet"
        console.print(
            f"Largest fall: {_pct(dd.depth, 1)} from the peak of {dd.peak} to {dd.bottom}; {back} ({dd.days(report.end)} days)"
        )
    t = table("One day at", "VaR>", "TRY>", "Expected shortfall>", "TRY>", "Normal VaR>", "Normal shortfall>")
    for h, n in zip(report.historical, report.normal):
        t.add_row(
            _pct(h.level, 0), _pct(h.var, 2), money(h.var * report.value), _pct(h.cvar, 2), money(h.cvar * report.value),
            _pct(n.var, 2), _pct(n.cvar, 2),
        )
    console.print(t)
    if report.backtests:
        t = table("Backtest", "Days>", "Exceptions>", "Expected>", "Kupiec p>", "Independence p>", "Both p>", "Verdict")
        for b in report.backtests:
            t.add_row(
                _pct(b.level, 0), str(b.days), str(b.exceptions), f"{b.expected:.1f}", f"{b.kupiec_p:.3f}",
                "—" if b.independence_p is None else f"{b.independence_p:.3f}",
                "—" if b.combined_p is None else f"{b.combined_p:.3f}", _verdict(b),
            )
        console.print(t)
        console.print(f"[dim]Each day's historical VaR from the {report.window} days before it, against that day's return.[/]")
    else:
        console.print(f"[dim]Backtest: needs more than {report.window} market days (--window sets the history used).[/]")
    if report.holdings:
        t = table("Holding", "Volatility a year>", "Largest fall>", "Correlation with the portfolio>")
        for h in report.holdings:
            t.add_row(
                escape(h.commodity), _pct(h.volatility, 1), _pct(h.drawdown.depth, 1) if h.drawdown else "—",
                "—" if h.correlation is None else f"{h.correlation:.2f}",
            )
        console.print(t)
    if report.correlations:
        t = table("Correlation", "", ">")
        for (a, b), c in sorted(report.correlations.items()):
            t.add_row(escape(a), escape(b), "—" if c is None else f"{c:.2f}")
        console.print(t)
    console.print(
        "[dim]Returns on market days in TRY. VaR: the loss of one day exceeded on 5 % (1 %) of days; expected shortfall: "
        "the mean loss on those days. Normal: the same from the returns' mean and spread.[/]"
    )


@app.command()
@guarded
def concentration(
    ctx: typer.Context,
    on: DateOption = None,
    account: Annotated[
        Optional[list[str]],
        typer.Option("--account", help="Accounts to look at (repeatable). Default: every financial asset (tiers 0–2)"),
    ] = None,
    threshold: Annotated[float, typer.Option(help="Share (per cent) above which one holding, bank or currency is flagged")] = 50,
    insured_limit: Annotated[
        Optional[str], typer.Option(help="Deposit insurance per person and bank, TRY (default: the TMSF limit of the year)")
    ] = None,
) -> None:
    """Where the money is: shares by holding, bank and currency, and deposits against the insurance limit."""
    from financeproject.reports.investments import concentration_report

    if not 0 < threshold < 100:
        raise FinanceError("--threshold is a share between 0 and 100.")
    at = day(on)
    with ledger(ctx) as s:
        report = concentration_report(
            s, at, account, threshold=threshold / 100, limit=amount(insured_limit) if insured_limit else None
        )
    console.print(f"[bold]Concentration[/] · {at} · {money(report.total)} TRY in {len(report.accounts)} accounts")
    for title, shares in (("Holding", report.by_holding), ("Institution", report.by_institution), ("Currency", report.by_currency)):
        t = table(title, "TRY>", "Share>")
        for sh in shares:
            t.add_row(escape(sh.name), money(sh.value), _pct(sh.share, 1))
        console.print(t)
    if report.effective_holdings:
        console.print(
            f"Herfindahl–Hirschman index {report.hhi:.3f}: as spread as {report.effective_holdings:.1f} equal holdings."
        )
    flags = report.flags()
    if flags:
        for f in flags:
            console.print(f"[yellow]• {escape(f)}[/]")
    else:
        console.print(f"[green]No holding, institution or currency is over {threshold:.0f} %, and no deposits are over the insured limit.[/]")
    if report.deposits:
        source = "given" if insured_limit else f"TMSF, {report.limit_year}"
        t = table("Owner", "Bank", "Deposits>", "Insured>", "Over>")
        for d in report.deposits:
            t.add_row(escape(d.owner), escape(d.institution), money(d.value), money(min(d.value, d.limit)), money(d.over))
        console.print(f"Deposit insurance: {money(report.limit, 0)} TRY per person and bank ({source})")
        console.print(t)
        if report.limit_year != at.year and not insured_limit:
            console.print(f"[yellow]The program knows the TMSF limit up to {report.limit_year}; give this year's with --insured-limit.[/]")
        console.print("[dim]Deposits: checking, time deposit, foreign currency and gold accounts with a bank set. A joint account's "
                      "insurance is shared by its holders; the ledger counts it for its owner (or 'shared').[/]")
    if report.missing:
        console.print(f"[yellow]Left out (no price): {', '.join(escape(m) for m in report.missing)}[/]")


# --------------------------------------------------------------------------- 05: portfolio theory

FrequencyOption = Annotated[str, typer.Option(help="Returns of each: weekly (default), daily or monthly")]
RiskFreeOption = Annotated[
    Optional[str],
    typer.Option("--risk-free", help="What cash earns, % a year (default: the TCMB policy rate of each day; 0 in another --unit)"),
]
CovarianceOption = Annotated[str, typer.Option(help="shrunk (Ledoit-Wolf, default) or sample")]


def _sample_lines(sample, what: str) -> None:
    console.print(
        f"[bold]{what}[/] · {sample.start} – {sample.end} · {len(sample.days) - 1} {sample.frequency} returns of "
        f"{len(sample.codes)} holdings"
    )
    _print_accounts(sample.accounts)
    rate = f"given: {_pct(sample.cash_now, 2)} a year" if sample.rate_source == "given" else (
        f"{sample.unit} itself, {_pct(sample.cash_now, 2)} a year" if sample.rate_source == "unit" else
        f"TRY at the TCMB policy rate, now {_pct(sample.cash_now, 1)} a year compounded (rate of {sample.rate_from}"
        + (", the copy shipped with the program; run 'finance price update'" if sample.rate_source == "bundled" else "")
        + ")"
    )
    console.print(f"[dim]Cash: {rate}[/]")
    if sample.limited_by:
        console.print(
            f"[dim]The window starts where the prices of {escape(sample.limited_by)} begin; older prices: "
            "finance price update --start YYYY-MM-DD[/]"
        )
    if sample.cash_like:
        console.print(f"[dim]Counted as cash (they barely move against it): {', '.join(escape(c) for c in sample.cash_like)}[/]")
    if sample.unpriced:
        console.print(f"[yellow]Left out (no price): {', '.join(escape(c) for c in sample.unpriced)}[/]")
    if sample.sparse:
        console.print(
            f"[yellow]Left out (too few prices for {sample.frequency} returns): {', '.join(escape(c) for c in sample.sparse)}[/]"
        )
    for code, on, r in sample.jumps[:5]:
        console.print(
            f"[yellow]{escape(code)} moved {_pct(r, 0)} in the period to {on}: a split nobody recorded? "
            "Update its prices, or the figures below are off.[/]"
        )


def _risk_free(text: str | None) -> float | None:
    return None if text is None else float(_percent(text, "--risk-free") * 100)


UnitOption = Annotated[
    str,
    typer.Option(
        "--unit",
        help="What returns are measured in: try (default), usd, gold (grams) or real (real TRY). Cash is then the unit itself (0 % unless --risk-free)",
    ),
]
MaxWeightOption = Annotated[
    Optional[str],
    typer.Option("--max-weight", help="The most any holding may be in least risk, the best ratio and the frontier, % (default: no cap)"),
]
ExpectedOption = Annotated[
    str,
    typer.Option("--expected-returns", help="How the means are estimated for the best ratio: sample (default), bayes-stein or black-litterman"),
]
AlsoOption = Annotated[
    Optional[list[str]],
    typer.Option("--also", help="A commodity you do not hold, weighed all the same (repeatable), for example TEFAS.AFT"),
]
MoreOption = Annotated[bool, typer.Option("--more", help="Show more: equal risk contribution, and below it the details of the figures")]


def _more_options(unit: str, max_weight: str | None, expected: str, also: list[str] | None) -> dict:
    """The options of the more parts, as the portfolio reports take them."""
    from financeproject.core import portfolio as pf
    from financeproject.reports.investments import GOLD_UNIT, REAL

    units = {"try": "TRY", "tl": "TRY", "real": REAL, "real try": REAL, "usd": "USD", "dollar": "USD", "gold": GOLD_UNIT, "gold (g)": GOLD_UNIT}
    ways = {"sample": pf.SAMPLE_MEANS, "bayes-stein": pf.BAYES_STEIN, "black-litterman": pf.BLACK_LITTERMAN}
    if unit.strip().lower() not in units:
        raise FinanceError("--unit is one of: try, usd, gold, real.")
    way = ways.get(expected.strip().lower().replace("_", "-"))
    if way is None:
        raise FinanceError(f"--expected-returns is one of: {', '.join(ways)}.")
    cap = None if max_weight is None else float(_percent(max_weight, "--max-weight"))
    return {"unit": units[unit.strip().lower()], "cap": cap, "returns": way, "also": tuple(also or ())}


def _option_lines(report) -> None:
    """What the more options did, in a line each (nothing when none was used)."""
    from financeproject.core import portfolio as pf
    from financeproject.reports.portfolio import MEANS_LABELS, TRY_UNIT

    sample = report.sample
    if sample.unit != TRY_UNIT:
        console.print(
            f"[dim]Measured in {escape(sample.unit)}, above cash, which here is {escape(sample.unit)} itself earning "
            f"{_pct(sample.cash_now, 1)} a year (--risk-free gives another rate). A holding that does not move against it "
            "counts as cash and is left out.[/]"
        )
        if sample.cpi_extrapolated:
            console.print("[dim]The period ends after the last CPI month: prices are held constant since.[/]")
    if sample.candidates:
        console.print(f"[dim]Not held, weighed all the same: {', '.join(escape(c) for c in sample.candidates)}[/]")
    if report.cap is not None:
        console.print(
            f"[dim]At most {_pct(report.cap, 0)} in any holding in least risk and the best ratio; hierarchical risk parity and "
            "equal risk contribution follow their own rules.[/]"
        )
    if report.returns != pf.SAMPLE_MEANS:
        extra = f", shrunk {_pct(getattr(report, 'returns_shrink', None), 0)} towards one value" if getattr(report, "returns_shrink", None) is not None else ""
        console.print(f"[dim]The best ratio is chosen from means estimated as: {MEANS_LABELS[report.returns]}{extra}.[/]")


@app.command()
@guarded
def frontier(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First day (default: as far back as every holding has prices, at most 3 years)")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last day (default: today)")] = None,
    account: PortfolioOption = None,
    frequency: FrequencyOption = "weekly",
    risk_free: RiskFreeOption = None,
    covariance: CovarianceOption = "shrunk",
    draws: Annotated[int, typer.Option(help="Resampled histories behind the ranges of the weights (0: none)")] = 200,
    unit: UnitOption = "try",
    max_weight: MaxWeightOption = None,
    expected_returns: ExpectedOption = "sample",
    also: AlsoOption = None,
    more: MoreOption = False,
) -> None:
    """Portfolios of the holdings: yours, equal weights, least risk, best return for its risk and hierarchical
    risk parity, with the efficient frontier and how much the weights depend on the sample. Not advice.

    More: --unit, --max-weight, --expected-returns and --also change what is weighed and how; --more adds the
    share of each portfolio's risk that every holding brings and the equal risk contribution portfolio."""
    from financeproject.reports.portfolio import LABELS, frontier_report

    if not 0 <= draws <= 2000:
        raise FinanceError("--draws is between 0 and 2000.")
    with ledger(ctx) as s:
        report = frontier_report(
            s, start=parse_date(start) if start else None, end=parse_date(end) if end else None, paths=account,
            frequency=frequency, risk_free=_risk_free(risk_free), method=covariance, draws=draws,
            **_more_options(unit, max_weight, expected_returns, also),
        )
    sample = report.sample
    _sample_lines(sample, "Portfolios of the holdings")
    _option_lines(report)
    from financeproject.core import portfolio as pf

    estimated = report.returns != pf.SAMPLE_MEANS
    t = table(
        "Holding", "Value TRY>", "Share now>", "A year, in the window>", "Above cash a year>", "90 % range>",
        *(["Expected above cash>"] if estimated else []), "Volatility>", "Ratio>",
    )
    for a in report.assets:
        t.add_row(
            escape(a.code) + (" (not held)" if a.candidate else ""), money(a.value, 0), _pct(a.weight, 1), _pct(a.grew, 1),
            _pct(a.excess, 1), f"{_pct(a.low, 0)} … {_pct(a.high, 0)}", *([_pct(a.expected, 1)] if estimated else []),
            _pct(a.volatility, 1), "—" if a.sharpe is None else f"{a.sharpe:.2f}",
        )
    console.print(t)
    console.print(f"[dim]Cash returned {_pct(report.cash_grew, 1)} a year in the window.[/]")
    above = "Expected above cash a year>" if estimated else "Above cash a year>"
    t = table("Portfolio", *(f"{escape(c)}>" for c in sample.codes), above, "Volatility>", "Ratio>")
    for p in report.portfolios:
        t.add_row(
            LABELS[p.key], *(_pct(w, 0) for w in p.weights), _pct(p.excess, 1), _pct(p.volatility, 1),
            "—" if p.sharpe is None else f"{p.sharpe:.2f}",
        )
    console.print(t)
    if report.portfolio("max_sharpe") is None:
        console.print(
            "[dim]No best return for its risk: no holding "
            + ("is expected to earn" if estimated else "earned")
            + " more than cash"
            + ("" if estimated else " in the window")
            + ".[/]"
        )
    ranged = [p for p in report.portfolios if p.low is not None]
    if ranged:
        t = table(f"Weights over {report.draws} resampled histories", *(f"{escape(c)}>" for c in sample.codes))
        for p in ranged:
            t.add_row(LABELS[p.key], *(f"{_pct(lo, 0)} … {_pct(hi, 0)}" for lo, hi in zip(p.low, p.high)))
        console.print(t)
    shown = report.frontier[:: max(1, len(report.frontier) // 6)]
    console.print(
        "Efficient frontier (volatility → above cash a year): "
        + ", ".join(f"{_pct(v, 1)} → {_pct(x, 1)}" for v, x in [*shown[:6], report.frontier[-1]])
    )
    if more:
        console.print("\n[bold]More[/]")
        erc = report.erc
        t = table("Portfolio", *(f"{escape(c)}>" for c in sample.codes), above, "Volatility>", "Ratio>")
        t.add_row(
            LABELS[erc.key], *(_pct(w, 0) for w in erc.weights), _pct(erc.excess, 1), _pct(erc.volatility, 1),
            "—" if erc.sharpe is None else f"{erc.sharpe:.2f}",
        )
        if erc.low is not None:
            t.add_row("  its range", *(f"{_pct(lo, 0)} … {_pct(hi, 0)}" for lo, hi in zip(erc.low, erc.high)), "", "", "")
        console.print(t)
        t = table("Share of the portfolio's risk from", *(f"{escape(c)}>" for c in sample.codes))
        for key, shares in report.contributions.items():
            t.add_row(LABELS[key], *(_pct(x, 0) for x in shares))
        console.print(t)
        for key, widest in report.over_cap:
            console.print(f"[dim]{LABELS[key]} has {_pct(widest, 0)} in one holding: the cap does not apply to it.[/]")
        console.print(
            "[dim]A share is the holding's weight times how much the variance moves when it grows, over the variance: a share above "
            "the weight says the holding moves with the rest; a negative one, that it offsets them. Equal risk contribution gives every "
            "holding the same share.[/]"
        )
    how = f"with the correlations shrunk towards their average by {_pct(report.shrinkage, 0)} (Ledoit-Wolf)" if report.shrinkage is not None else "of the sample"
    console.print(
        f"[dim]Returns are measured above cash; the ratio is return above cash over volatility (Sharpe). Covariance {how}. "
        "The ranges: the periods drawn again with replacement, the portfolios chosen again (5th to 95th percentile). "
        "A wide range says the portfolio is mostly the sample's noise. A ratio below zero says little: when less than "
        "cash was earned, less risk makes it worse, not better. This describes the past; it is not advice.[/]"
    )


@app.command()
@guarded
def backtest(
    ctx: typer.Context,
    start: Annotated[Optional[str], typer.Option(help="First day (default: as far back as every holding has prices, at most 3 years)")] = None,
    end: Annotated[Optional[str], typer.Option(help="Last day (default: today)")] = None,
    account: PortfolioOption = None,
    frequency: FrequencyOption = "weekly",
    risk_free: RiskFreeOption = None,
    covariance: CovarianceOption = "shrunk",
    window: Annotated[Optional[int], typer.Option(help="Periods behind each choice (default: 52 weeks, 250 days or 36 months; at most half the history)")] = None,
    step: Annotated[Optional[int], typer.Option(help="Periods between rebalancings (default: about a month)")] = None,
    unit: UnitOption = "try",
    max_weight: MaxWeightOption = None,
    expected_returns: ExpectedOption = "sample",
    also: AlsoOption = None,
    cost: Annotated[Optional[str], typer.Option("--cost", help="Costs of trading: % of every amount bought or sold at a rebalancing (default: none)")] = None,
    more: MoreOption = False,
) -> None:
    """Out of sample: each portfolio chosen from the past only, held, chosen again; how it did against equal weights.

    More: --unit, --max-weight, --expected-returns, --also and --cost change what is weighed and how; --more adds the
    equal risk contribution portfolio and the test of the Sharpe ratios that allows for autocorrelation and heavy tails."""
    from financeproject.reports.portfolio import LABELS, walk_report

    with ledger(ctx) as s:
        report = walk_report(
            s, start=parse_date(start) if start else None, end=parse_date(end) if end else None, paths=account,
            frequency=frequency, risk_free=_risk_free(risk_free), method=covariance, window=window, step=step,
            cost=0.0 if cost is None else float(_percent(cost, "--cost")), **_more_options(unit, max_weight, expected_returns, also),
        )
    _sample_lines(report.sample, "Out of sample")
    _option_lines(report)
    if report.cost:
        console.print(f"[dim]Costs: {_pct(report.cost, 2)} of every amount bought or sold at a rebalancing, taken off the returns below.[/]")
    console.print(
        f"Chosen from the {report.window} periods before, held for {report.step}, from {report.days[0]} to "
        f"{report.days[-1]} ({report.tested} periods). Cash returned {_pct(report.cash_grew, 1)} a year."
    )
    t = table("Portfolio", "A year>", "Above cash>", "Volatility>", "Ratio>", "Largest fall>", "Traded each time>", "Against 1/N>", "p>")
    for line in report.lines:
        t.add_row(
            LABELS[line.key], _pct(line.grew, 1), _pct(line.excess, 1), _pct(line.volatility, 1),
            "—" if line.sharpe is None else f"{line.sharpe:.2f}", _pct(line.drawdown, 1), _pct(line.turnover, 1),
            "" if line.key == "equal" else _pct(line.ahead[-1], 1), "—" if line.p_value is None else f"{line.p_value:.2f}",
        )
    console.print(t)
    fallbacks = next((line.fallbacks for line in report.lines if line.key == "max_sharpe"), 0)
    if fallbacks:
        console.print(f"[dim]Best return for its risk: at {fallbacks} of the rebalancings nothing had beaten cash, and least risk was held instead.[/]")
    if more:
        console.print("\n[bold]More[/]")
        t = table("Portfolio", "A year>", "Above cash>", "Volatility>", "Ratio>", "Largest fall>", "Traded each time>", "Against 1/N>", "p>")
        for line in report.extra:
            t.add_row(
                LABELS[line.key], _pct(line.grew, 1), _pct(line.excess, 1), _pct(line.volatility, 1),
                "—" if line.sharpe is None else f"{line.sharpe:.2f}", _pct(line.drawdown, 1), _pct(line.turnover, 1),
                _pct(line.ahead[-1], 1), "—" if line.p_value is None else f"{line.p_value:.2f}",
            )
        console.print(t)
        t = table("Same Sharpe ratio as 1/N?", "p (Jobson-Korkie)>", "p (robust)>", *(["Costs a year>"] if report.cost else []))
        for line in (*report.lines, *report.extra):
            if line.key == "equal":
                continue
            t.add_row(
                LABELS[line.key], "—" if line.p_value is None else f"{line.p_value:.2f}",
                "—" if line.robust_p is None else f"{line.robust_p:.2f}", *([_pct(line.fees, 2)] if report.cost else []),
            )
        console.print(t)
        console.print(
            "[dim]Robust p: the same question as p, answered by the test of Ledoit and Wolf (2008), which allows for returns that "
            "follow one another and for heavy tails (blocks of consecutive periods drawn again 1,000 times). Where the two differ, "
            "trust the robust one.[/]"
        )
    console.print(
        "[dim]Against 1/N: its growth over that of equal weights. p: the chance of a difference in the ratios at "
        "least this large if the two were equally good (Jobson-Korkie, Memmel); under 0.05 is rare in a history this "
        "short. A ratio below zero says little: when less than cash was earned, less risk makes it worse, not better. "
        "Traded: the share of the portfolio sold and bought again at a rebalancing; "
        + ("the tax on gains is not counted. " if report.cost else "costs and taxes are not counted (--cost counts the costs). ")
        + "This describes the past; it is not advice.[/]"
    )


# --------------------------------------------------------------------------- 06: cash-flow forecast


def _inflation(text: str | None) -> float | None:
    """'30' or '30,5' (per cent a year) → 0.30; None stays None."""
    return None if text is None else float(parse_decimal(text) / 100)


def _chance(value: float, draws: int) -> str:
    if value <= 0:
        return f"none of the {draws:,} futures"
    if value >= 1:
        return f"all of the {draws:,} futures"
    return _pct(value, 1)


@app.command()
@guarded
def forecast(
    ctx: typer.Context,
    days: Annotated[int, typer.Option(help="How many days ahead (1 to 366)")] = 90,
    on: Annotated[Optional[str], typer.Option("--date", help="Forecast from the end of this day (default: today)")] = None,
    inflation: Annotated[
        Optional[str], typer.Option(help="Price rise a year, in per cent, instead of the last twelve months' (e.g. 30)")
    ] = None,
    buffer: Annotated[Optional[str], typer.Option(help="Also give the chance of the cash going under this amount")] = None,
    payments: Annotated[bool, typer.Option("--payments", help="List the payments and receipts the forecast expects")] = False,
    draws: Annotated[int, typer.Option(help="Futures simulated (100 to 10,000)")] = 2000,
    seed: Annotated[Optional[int], typer.Option(help="Random seed: the same seed gives the same forecast")] = None,
) -> None:
    """The cash accounts (tier 0) over the next days: the balance to expect, the range it stays in, its lowest point.

    Known flows (loan installments, recurring payments, credit card bills) fall on their days; the rest is drawn from
    the past. The ranges are prediction intervals: 'finance forecast-backtest' shows how often the real balance
    stayed inside them."""
    from financeproject.core.forecast import SEED
    from financeproject.reports.forecast import LABELS, LINES
    from financeproject.reports.forecast import forecast as make_forecast

    origin = day(on)
    thresholds = (0.0,) if buffer is None else (0.0, float(amount(buffer)))
    with ledger(ctx) as s:
        f = make_forecast(
            s, origin, days, inflation=_inflation(inflation), thresholds=thresholds, draws=draws, seed=SEED if seed is None else seed
        )
    paths = f.paths
    console.print(
        f"[bold]Cash forecast[/] · {origin} – {f.dates[-1]} · cash, checking and foreign currency accounts · "
        f"TRY at the prices of {origin}"
    )
    console.print(
        f"Cash on {origin}: [bold]{money(f.start, 0)}[/]. In {days} days: [bold]{money(f.median[-1], 0)}[/] "
        f"(80 % range {money(paths[0.1][-1], 0)} – {money(paths[0.9][-1], 0)})."
    )
    marks = sorted({d for d in (7, 14, 30, 60, 90, 180, 270) if d < days} | {days})
    t = table("In>", "Date", "Expected>", "80 % range>", "95 % range>")
    for d in marks:
        k = d - 1
        t.add_row(
            f"{d} days", str(f.dates[k]), money(f.median[k], 0),
            f"{money(paths[0.1][k], 0)} – {money(paths[0.9][k], 0)}", f"{money(paths[0.025][k], 0)} – {money(paths[0.975][k], 0)}",
        )
    console.print(t)

    shown = [
        line for line in LINES
        if line in ("income", "expenses", "investing", "cards", "loans") or any(abs(m.flows.get(line, 0.0)) >= 0.5 for m in f.months)
    ]

    def heading(m) -> str:
        whole = m.first.day == 1 and (m.last + timedelta(days=1)).day == 1
        return f"{_short_month(m.month)}" + ("" if whole else f"\n{m.first.day}–{m.last.day}") + ">"

    t = table("", *(heading(m) for m in f.months), "Total>")
    for line in shown:
        t.add_row("  " + LABELS[line], *(money(m.flows.get(line, 0.0), 0) for m in f.months), money(f.totals.get(line, 0.0), 0))
    t.add_section()
    t.add_row("[bold]Net change[/]", *(f"[bold]{money(m.net, 0)}[/]" for m in f.months), f"[bold]{money(sum(f.totals.values()), 0)}[/]")
    t.add_row("[bold]Cash at the end[/]", *(f"[bold]{money(m.closing, 0)}[/]" for m in f.months), "")
    t.add_row("  80 % range, low", *(money(m.low, 0) for m in f.months), "")
    t.add_row("  80 % range, high", *(money(m.high, 0) for m in f.months), "")
    console.print(t)

    low = f.lowest
    console.print(
        f"Lowest the cash gets on the way: about [bold]{money(low.median, 0)}[/] (80 % range {money(low.low, 0)} – "
        f"{money(low.high, 0)}), most likely around {low.day}."
    )
    for threshold, chance in f.below.items():
        console.print(
            f"Chance of the cash going under {'zero' if threshold == 0 else money(threshold, 0)} at some point: {_chance(chance, f.draws)}."
        )

    if payments:
        t = table("Date", "What", "In>", "Out>", "Note")
        for k in f.known:
            notes = []
            if not k.exact:
                notes.append("≈")
            if k.late:
                notes.append("late")
            if k.kind == "card":
                notes.append("so far" if k.more else "statement closed")
                if k.parts:
                    notes.append(f"incl. {money(k.parts, 0)} installments")
            elif k.kind == "loan":
                notes.append("installment")
            elif k.raised:
                notes.append("with the raise expected by then")
            t.add_row(
                str(k.on), escape(k.label[:40]), money(k.amount, 0) if k.amount > 0 else "", money(-k.amount, 0) if k.amount < 0 else "",
                escape(" ".join(notes)),
            )
        console.print("\n[bold]Payments and receipts expected[/]")
        console.print(t)
        console.print(
            "[dim]≈ = the usual amount; the forecast draws what it will really be. 'so far' = a card bill whose statement has not "
            "closed: what is still to be bought will be added.[/]"
        )
        for c in f.cards:
            if c.modeled:
                console.print(
                    f"[dim]{escape(c.account.split(':')[-1])}: the statement closes on day {c.cut_day} (the last day of a shorter "
                    f"month) and is paid on day {c.pay_day}, found from {c.payments} payments ({_pct(c.error, 0)} unexplained). "
                    f"Owed: {money(c.owed, 0)}.[/]"
                )
    for note in f.notes:
        console.print(f"[yellow]Note:[/] {escape(str(note))}")
    console.print(
        f"[dim]{f.draws:,} futures. What is known falls on its day; the rest is drawn from the past {f.weeks} weeks. Prices rise "
        f"{_pct(f.inflation, 1)} a year ({f.inflation_source}). On made-up households of many kinds the ranges held about as "
        "often as they say; try them on your own past with 'finance forecast-backtest'. This describes what the past suggests; "
        "it is not advice.[/]"
    )


@app.command("forecast-backtest")
@guarded
def forecast_backtest(
    ctx: typer.Context,
    days: Annotated[int, typer.Option(help="How far ahead each forecast looks (1 to 366)")] = 60,
    step: Annotated[int, typer.Option(help="Days between the forecasts")] = 14,
    inflation: Annotated[
        Optional[str], typer.Option(help="Price rise a year, in per cent, instead of the last twelve months' (e.g. 30)")
    ] = None,
    draws: Annotated[int, typer.Option(help="Futures simulated for each forecast (100 to 10,000)")] = 1000,
    seed: Annotated[Optional[int], typer.Option(help="Random seed")] = None,
) -> None:
    """How the forecast would have done: stand at past days, forecast from what the ledger held then, compare with what happened.

    The forecast is also compared with one that knows nothing of the calendar (the net flow of any such number of days
    in the last 180) and with 'the balance stays'."""
    from financeproject.core.forecast import SEED
    from financeproject.reports.forecast import INTERVALS
    from financeproject.reports.forecast import backtest as run_backtest

    with ledger(ctx) as s:
        bt = run_backtest(s, days=days, step=step, draws=draws, seed=SEED if seed is None else seed, inflation=_inflation(inflation))
    console.print(
        f"[bold]Forecast backtest[/] · {len(bt.origins)} forecasts, {bt.step} days apart, from {bt.origins[0]} to {bt.origins[-1]}, "
        f"each {bt.days} days ahead · TRY at the prices of each forecast's day"
    )

    def horizon(h: int | None) -> str:
        return "all days" if h is None else str(h)

    t = table("Days ahead>", "Compared>", *(f"{_pct(share, 0)}>" for share in INTERVALS))
    for row in bt.rows:
        t.add_row(horizon(row.horizon), f"{row.plan.n:,}", *(_pct(row.plan.coverage.get(share), 0) for share in INTERVALS))
    console.print("\n[bold]How often the real balance was inside the range[/]  [dim]should be near the heading[/]")
    console.print(t)
    t = table("Days ahead>", "Forecast error>", "No calendar>", "Balance stays>", "Forecast score>", "No calendar score>")
    for row in bt.rows:
        t.add_row(
            horizon(row.horizon), money(row.plan.mae, 0), money(row.baseline.mae, 0) if row.baseline else "—", money(row.naive_mae, 0),
            money(row.plan.interval, 0), money(row.baseline.interval, 0) if row.baseline else "—",
        )
    console.print("\n[bold]How far off[/]  [dim]TRY; lower is better[/]")
    console.print(t)
    console.print(
        "[dim]Error: the average distance of the median from the real balance. Score: the interval score of the four-in-five "
        "range (Gneiting and Raftery 2007), which charges for width and for misses; lower is better. No calendar: the same "
        "ranges from the net flow of any such number of days of the last 180, knowing no payment day. Each forecast used the "
        "ledger as it was then, and nothing after. Intervals that hold less often than their heading are too narrow: take "
        "them as a floor on the uncertainty.[/]"
    )


# --------------------------------------------------------------------------- 07: unusual payments


@app.command("anomalies")
@guarded
def anomalies_cmd(
    ctx: typer.Context,
    days: Annotated[int, typer.Option(help="How many days back to look")] = 60,
    on: Annotated[Optional[str], typer.Option("--date", help="Look back from the end of this day (default: today)")] = None,
    sensitivity: Annotated[
        str, typer.Option(help="low, normal or high: how many false alarms are put up with to find more")
    ] = "normal",
) -> None:
    """Payments that stand out: far from what they usually are, charged twice, or large and to somebody new.

    A payment of a recurring series is compared with the series' earlier amounts, any other payment with the last ones
    at its payee; amounts of different days are put in the same prices first. Only what is worth a look is listed (a
    share of a month's spending). A payment listed may well be fine: this is where to look first."""
    from financeproject.core.anomaly import SENSITIVITY
    from financeproject.reports.anomalies import WARNING, WHAT, label_of, scan, what

    level = SENSITIVITY[_check_choice(sensitivity, tuple(SENSITIVITY), "--sensitivity")]
    with ledger(ctx) as s:
        report = scan(s, day(on), days, sensitivity)
    title = f"Unusual payments, {report.today - timedelta(days=days - 1)} – {report.today}"
    if report.findings:
        t = table("Date", "#>", "Payee", "Amount>", "Why", title=title)
        for f in report.findings:
            code, parts = what(f, money, _pct)
            color = "yellow" if f.severity == WARNING else "cyan"
            t.add_row(
                str(f.on), str(f.transaction_id), escape(f.label), f"{money(f.amount * f.direction)} {f.commodity}",
                f"[{color}]{label_of(f)}[/]\n{escape(WHAT[code].format(**parts))}",
            )
        console.print(t)
    else:
        console.print(f"[bold]{title}[/]\nNothing stands out.")
    console.print(
        f"[dim]{report.checked} payments looked at, {report.compared} of them compared with earlier ones; differences under "
        f"{money(report.matter, 0)} TRY are left out.[/]"
    )
    if "short" in report.notes:
        console.print("[yellow]The ledger goes back less than three months: little can be judged yet.[/]")
    elif report.findings:
        console.print(
            f"[dim]At this sensitivity about {level.budget:g} false alarms a year are accepted for recurring payments, and as many "
            "for the others; amounts that vary wildly give more.[/]"
        )


# --------------------------------------------------------------------------- 08: scenarios


def _at(text: str, default_month: bool = True) -> tuple[str, date | None]:
    """'30@2027-03' → ('30', 2027-03-01); '30' → ('30', None). A day is read too: '250000@2027-05-14'."""
    from financeproject.core.dates import parse_month

    if "@" not in text:
        return text.strip(), None
    value, when = text.rsplit("@", 1)
    when = when.strip()
    if default_month and len(when.split("-")) == 2:
        return value.strip(), parse_month(when)
    return value.strip(), day(when)


def _fraction(text: str) -> float:
    """'30' or '-12,5' (per cent) → 0.30 or -0.125."""
    return float(parse_decimal(text.strip().rstrip("%")) / 100)


def _events(
    inflation: str | None,
    dollar: list[str] | None,
    gold: list[str] | None,
    rate: list[str] | None,
    no_income: list[str] | None,
    income: list[str] | None,
    income_of: str | None,
    spending: list[str] | None,
    raises: list[str] | None,
    pay: list[str] | None,
    buy: list[str] | None,
    loan: list[str] | None,
):
    from financeproject.reports.scenario import Event

    events = []
    if inflation is not None:
        events.append(Event("inflation", None, _fraction(inflation)))
    for kind, values in (("lira", dollar), ("gold", gold), ("income", income), ("spending", spending)):
        for text in values or ():
            value, on = _at(text)
            events.append(Event(kind, on, _fraction(value), label=income_of or "" if kind == "income" else ""))
    for text in rate or ():
        value, on = _at(text)
        events.append(Event("rate", on, _fraction(value)))
    for text in no_income or ():
        value, on = _at(text)
        events.append(Event("stop", on, count=int(value), label=income_of or ""))
    for text in raises or ():
        what, _, rest = text.rpartition(":")
        if not what:
            raise FinanceError(f"Give a raise as NAME:PER CENT@MONTH, for example 'Landlord:35@2027-03', not {text!r}.")
        value, on = _at(rest)
        events.append(Event("raise", on, _fraction(value), label=what.strip()))
    for keep, values in ((False, pay), (True, buy)):
        for text in values or ():
            value, on = _at(text, default_month=False)
            events.append(Event("payment", on, float(amount(value)), keep=keep, label="purchase" if keep else "payment"))
    for text in loan or ():
        value, on = _at(text, default_month=False)
        parts = value.split(":")
        if len(parts) != 3:
            raise FinanceError(f"Give a loan as AMOUNT:INSTALLMENTS:MONTHLY RATE, for example '200000:24:3.49', not {text!r}.")
        events.append(Event("loan", on, float(amount(parts[0])), count=int(parts[1]), rate=_fraction(parts[2])))
    return events


InflationOption = Annotated[
    Optional[str], typer.Option("--inflation", help="Prices rise this much a year, in per cent, instead of the last twelve months' pace")
]
DollarOption = Annotated[
    Optional[list[str]],
    typer.Option("--dollar", help="The dollar and the euro cost PER CENT more in a month: 30 or 30@2027-03 (default: the first whole month)"),
]
GoldOption = Annotated[Optional[list[str]], typer.Option("--gold", help="Gold, in dollars, changes by PER CENT in a month: -20@2027-06")]
RateOption = Annotated[Optional[list[str]], typer.Option("--rate", help="The policy rate is PER CENT a year from a month on: 25@2027-01")]
NoIncomeOption = Annotated[
    Optional[list[str]],
    typer.Option("--no-income", help="The income stops for MONTHS months from a month on (0: for good): 6@2027-03"),
]
IncomeOption = Annotated[Optional[list[str]], typer.Option("--income", help="The income changes by PER CENT from a month on: -20@2027-01")]
IncomeOfOption = Annotated[
    Optional[str], typer.Option("--income-of", help="Only this income (its name as 'finance forecast --payments' shows it) stops or changes")
]
SpendingOption = Annotated[
    Optional[list[str]], typer.Option("--spending", help="What is spent without a schedule changes by PER CENT from a month on: 10@2027-01")
]
RaiseOption = Annotated[
    Optional[list[str]], typer.Option("--raise", help="A fixed amount is raised by PER CENT in a month: 'Landlord:35@2027-03'")
]
PayOption = Annotated[
    Optional[list[str]], typer.Option("--pay", help="A one-off payment in today's prices, spent: 150000@2027-07-01")
]
BuyOption = Annotated[
    Optional[list[str]], typer.Option("--buy", help="A one-off purchase in today's prices of something that keeps its value: 900000@2027-05-01")
]
LoanOption = Annotated[
    Optional[list[str]], typer.Option("--loan", help="A new loan, AMOUNT:INSTALLMENTS:MONTHLY RATE: 200000:24:3.49@2027-05-01")
]
MonthsOption = Annotated[int, typer.Option(help="How many whole months after this one (1 to 60)")]
OnOption = Annotated[Optional[str], typer.Option("--date", help="Start from the end of this day (default: today)")]


def _event_text(e) -> str:
    when = "" if e.on is None else (f" in {e.on:%Y-%m}" if e.on.day == 1 and e.kind not in ("payment", "loan") else f" on {e.on}")
    who = f" ({e.label})" if e.label and e.kind in ("stop", "income") else ""
    if e.kind == "inflation":
        return f"prices rise {_pct(e.value, 1)} a year"
    if e.kind == "lira":
        return f"the dollar and the euro cost {_pct(e.value, 0)} more{when or ' in the first month'}"
    if e.kind == "gold":
        return f"gold changes by {_pct(e.value, 0)} in dollars{when or ' in the first month'}"
    if e.kind == "rate":
        return f"the policy rate is {_pct(e.value, 1)}{' from ' + f'{e.on:%Y-%m}' if e.on else ''}"
    if e.kind == "stop":
        length = "for good" if not e.count else f"for {e.count} months"
        return f"the income{who} stops {length}{' from ' + f'{e.on:%Y-%m}' if e.on else ''}"
    if e.kind == "income":
        return f"the income{who} changes by {_pct(e.value, 0)}{' from ' + f'{e.on:%Y-%m}' if e.on else ''}"
    if e.kind == "spending":
        return f"spending without a schedule changes by {_pct(e.value, 0)}{' from ' + f'{e.on:%Y-%m}' if e.on else ''}"
    if e.kind == "raise":
        return f"{e.label} is raised by {_pct(e.value, 0)}{when}"
    if e.kind == "payment":
        what = "paid for something that keeps its value" if e.keep else "spent"
        return f"{money(e.value, 0)} (today's prices) {what}{when}"
    return f"a loan of {money(e.value, 0)} in {e.count} installments at {_pct(e.rate, 2)} a month{when}"


@app.command()
@guarded
def scenario(
    ctx: typer.Context,
    months: MonthsOption = 24,
    on: OnOption = None,
    inflation: InflationOption = None,
    dollar: DollarOption = None,
    gold: GoldOption = None,
    rate: RateOption = None,
    no_income: NoIncomeOption = None,
    income: IncomeOption = None,
    income_of: IncomeOfOption = None,
    spending: SpendingOption = None,
    raises: RaiseOption = None,
    pay: PayOption = None,
    buy: BuyOption = None,
    loan: LoanOption = None,
    buffer: Annotated[Optional[str], typer.Option(help="Also give the chance of the cash going under this amount")] = None,
    draws: Annotated[int, typer.Option(help="Futures simulated (100 to 5,000)")] = 1000,
    seed: Annotated[Optional[int], typer.Option(help="Random seed: the same seed gives the same figures")] = None,
) -> None:
    """The household month by month for years: cash and net worth, the range they stay in, and what if.

    Years of the past markets (prices, the dollar, the euro, gold, the policy rate) are drawn in blocks of twelve
    months; on each the household's own flows are drawn as the forecast draws them. With what-if options the same
    futures are shown with and without them."""
    from financeproject.core.scenario import SEED
    from financeproject.reports.scenario import scenario as run

    origin = day(on)
    events = _events(inflation, dollar, gold, rate, no_income, income, income_of, spending, raises, pay, buy, loan)
    with ledger(ctx) as s:
        r = run(
            s, origin, months, events, draws=draws, buffer=0.0 if buffer is None else float(amount(buffer)),
            seed=SEED if seed is None else seed,
        )
    o, base = r.outcome, r.baseline
    end = o.months[-1].end
    console.print(
        f"[bold]Scenario[/] · {origin} – {end} · {o.draws:,} futures · cash and net worth in TRY at the prices of {origin}"
    )
    console.print(f"On {origin}: cash [bold]{money(o.start_cash, 0)}[/], net worth [bold]{money(o.start_worth, 0)}[/].")
    if events:
        console.print("What if: " + "; ".join(escape(_event_text(e)) for e in r.events) + ".")
    step = 3 if months <= 24 else 6
    marks = sorted({k for k in range(step, months + 1, step)} | {1, months})
    columns = ["Month", "Cash>", "80 % range>", "Net worth>", "80 % range>", "In USD>", "Gold g>"]
    if base is not None:
        columns.insert(5, "Without>")
    t = table(*columns)
    for k in marks:
        m = o.months[k]
        row = [
            _short_month(m.month), money(m.cash[0.5], 0), f"{money(m.cash[0.1], 0)} – {money(m.cash[0.9], 0)}",
            money(m.worth[0.5], 0), f"{money(m.worth[0.1], 0)} – {money(m.worth[0.9], 0)}",
            money(m.worth_usd, 0), money(m.worth_gold, 0),
        ]
        if base is not None:
            row.insert(5, money(base.months[k].worth[0.5], 0))
        t.add_row(*row)
    console.print(t)
    console.print(
        f"Net worth at the end: [bold]{money(o.end_worth[0.5], 0)}[/] (80 % range {money(o.end_worth[0.1], 0)} – "
        f"{money(o.end_worth[0.9], 0)}; 90 % {money(o.end_worth[0.05], 0)} – {money(o.end_worth[0.95], 0)})"
        + (f"; without the what-if {money(base.end_worth[0.5], 0)}." if base is not None else ".")
    )
    console.print(
        f"If the markets went exactly as expected: {money(r.central.end_worth[0.5], 0)}."
        f" In dollars {money(o.end_worth_usd, 0)}, in grams of gold {money(o.end_worth_gold, 0)} (medians)."
    )
    low = o.lowest
    console.print(
        f"Lowest the cash gets on the way: about [bold]{money(low[0.5], 0)}[/] (80 % range {money(low[0.1], 0)} – "
        f"{money(low[0.9], 0)}). Chance of it going under {'zero' if not r.buffer else money(r.buffer, 0)} at some point: "
        f"{_chance(o.below, o.draws)}" + (f" (without the what-if {_chance(base.below, base.draws)})." if base is not None else ".")
    )
    for note in r.notes:
        console.print(f"[yellow]Note:[/] {escape(str(note))}")
    console.print(
        f"[dim]Prices rise {_pct(r.setup.inflation, 1)} a year as expected, and as much more or less as they did in the past "
        f"years drawn ({len(r.setup.history)} months to {r.setup.history.months[-1]:%Y-%m}); the dollar and the euro keep "
        f"their real value, gold its value in dollars, the policy rate ({_pct(r.setup.rate, 1)}) stays, but for what those years "
        "did beyond what was expected then. 'finance stress' shows the past crises one by one, 'finance sensitivity' what "
        "the outcome depends on most. This describes what the past suggests; it is not advice.[/]"
    )


@app.command()
@guarded
def stress(
    ctx: typer.Context,
    months: MonthsOption = 24,
    on: OnOption = None,
    inflation: InflationOption = None,
    dollar: DollarOption = None,
    gold: GoldOption = None,
    rate: RateOption = None,
    no_income: NoIncomeOption = None,
    income: IncomeOption = None,
    income_of: IncomeOfOption = None,
    spending: SpendingOption = None,
    raises: RaiseOption = None,
    pay: PayOption = None,
    buy: BuyOption = None,
    loan: LoanOption = None,
) -> None:
    """The household through the past crises, each as if it began next month, and through every past period as long.

    What a crisis did beyond what was expected then (prices, the dollar, the euro, gold, the policy rate, month by
    month) is added to what is expected now; the household's flows are what they are expected to be."""
    import numpy as np

    from financeproject.reports.scenario import EPISODE_NAMES
    from financeproject.reports.scenario import stress as run

    origin = day(on)
    events = _events(inflation, dollar, gold, rate, no_income, income, income_of, spending, raises, pay, buy, loan)
    with ledger(ctx) as s:
        r = run(s, origin, months, events)
    c = r.central
    console.print(
        f"[bold]Stress test[/] · {origin} – {c.months[-1].end} · net worth and cash in TRY at the prices of {origin}"
    )
    if events:
        console.print("What if, in every row: " + "; ".join(escape(_event_text(e)) for e in events) + ".")
    t = table("As if it were", "Dollar>", "Prices>", "Lowest cash>", "Net worth at the end>", "Against expected>")
    t.add_row("as expected", f"{_pct(c.dollar, 0)}", f"{_pct(c.prices, 0)}", money(c.lowest, 0), money(c.end_worth, 0), "")
    for e in sorted(r.episodes, key=lambda e: e.end_worth):
        name = EPISODE_NAMES[e.key] + ("" if e.known == months else f" ({e.known} months known)")
        t.add_row(
            escape(name), _pct(e.dollar, 0), _pct(e.prices, 0), money(e.lowest, 0), money(e.end_worth, 0),
            money(e.end_worth - c.end_worth, 0),
        )
    console.print(t)
    if len(r.starts):
        order = np.argsort(r.every_worth)
        worst, best = r.starts[order[0]], r.starts[order[-1]]
        q = np.quantile(r.every_worth, [0.1, 0.5, 0.9])
        console.print(
            f"Every past start from {r.starts[0]:%Y-%m} to {r.starts[-1]:%Y-%m} ({len(r.starts)} of them): net worth at the end "
            f"from {money(r.every_worth.min(), 0)} (as if from {worst:%Y-%m}) to {money(r.every_worth.max(), 0)} "
            f"(from {best:%Y-%m}); 80 % of them {money(q[0], 0)} – {money(q[2], 0)}, half below {money(q[1], 0)}. "
            f"Lowest cash on the way: {money(r.every_lowest.min(), 0)} at worst."
        )
    for note in r.notes:
        console.print(f"[yellow]Note:[/] {escape(str(note))}")
    console.print(
        "[dim]Dollar, prices: how much more they cost at the end than now. A crisis is added to what is expected now: one that "
        "came when prices rose slowly is as much faster now as it was then. The past is no forecast; it shows what has "
        "happened. Not advice.[/]"
    )


@app.command()
@guarded
def sensitivity(
    ctx: typer.Context,
    months: MonthsOption = 24,
    on: OnOption = None,
    inflation: InflationOption = None,
    dollar: DollarOption = None,
    gold: GoldOption = None,
    rate: RateOption = None,
    no_income: NoIncomeOption = None,
    income: IncomeOption = None,
    income_of: IncomeOfOption = None,
    spending: SpendingOption = None,
    raises: RaiseOption = None,
    pay: PayOption = None,
    buy: BuyOption = None,
    loan: LoanOption = None,
    samples: Annotated[int, typer.Option(help="Rows of each sample (256 to 8,192); the model runs this times eight")] = 1024,
    seed: Annotated[Optional[int], typer.Option(help="Random seed")] = None,
) -> None:
    """Which uncertain assumption the household's net worth and lowest cash depend on most (Sobol indices).

    Six assumptions are drawn each on its own, as far as past periods as long went: how fast prices rise, how much more
    the dollar and the euro cost beyond that, gold, the policy rate, how generous raises are, and how much is spent
    without a schedule."""
    import numpy as np

    from financeproject.core.scenario import SEED
    from financeproject.reports.scenario import sensitivity as run

    if not 256 <= samples <= 8192:
        raise FinanceError("The samples are between 256 and 8,192.")
    origin = day(on)
    events = _events(inflation, dollar, gold, rate, no_income, income, income_of, spending, raises, pay, buy, loan)
    with ledger(ctx) as s:
        r = run(s, origin, months, events, samples=samples, seed=SEED if seed is None else seed)
    horizon = r.setup.grid.ends[-1]
    console.print(f"[bold]What matters most[/] · {origin} – {horizon} · {r.runs:,} runs · TRY at the prices of {origin}")
    if events:
        console.print("What if, in every run: " + "; ".join(escape(_event_text(e)) for e in events) + ".")
    names = {
        "inflation": "Inflation",
        "lira": "Dollar and euro beyond prices",
        "gold": "Gold in dollars",
        "rate": "Policy rate",
        "raises": "Raises",
        "spending": "Spending without a schedule",
    }

    def assumed(factor: str) -> str:
        lo, hi = r.ranges[factor]
        if factor == "rate":
            return f"{_pct(lo, 0)} to {_pct(hi, 0)} points by the end"
        if factor == "raises":
            return "the smallest to the largest of the past"
        if factor == "spending":
            return f"{_pct(lo, 0)} to {_pct(hi, 0)}"
        return f"{_pct(lo, 0)} to {_pct(hi, 0)} a year"

    titles = {"worth": f"Net worth on {horizon}", "lowest": "Lowest cash on the way"}
    for outcome, ix in r.indices.items():
        console.print(
            f"\n[bold]{titles[outcome]}[/]  [dim]{money(ix.mean, 0)} on average, give or take {money(ix.std, 0)}[/]"
        )
        if r.steady(outcome):
            console.print("It hardly depends on these assumptions: none of them moves it by much.")
            continue
        t = table("Assumption", "Beyond expected, 90 % of the past>", "Alone>", "With the others>")
        for i in np.argsort(-ix.total):
            factor = ix.names[i]
            lo, hi = ix.total_range[i]
            t.add_row(
                names[factor], assumed(factor), _pct(max(ix.first[i], 0.0), 0),
                f"{_pct(max(ix.total[i], 0.0), 0)} [dim]({_pct(max(lo, 0.0), 0)}–{_pct(max(hi, 0.0), 0)})[/]",
            )
        console.print(t)
    for note in r.notes:
        console.print(f"[yellow]Note:[/] {escape(str(note))}")
    console.print(
        "[dim]Alone: the share of the outcome's ups and downs that knowing this one assumption would take away. With the "
        "others: the share it has a part in, alone or together with others (Sobol indices; Saltelli et al. 2010, Jansen "
        "1999). The assumptions are drawn independently of each other, which the past markets were not: in a crisis they go "
        "together, as 'finance stress' shows. Not advice.[/]"
    )


# --------------------------------------------------------------------------- 09: your inflation, budgets, goals


def _group_name(code: str) -> str:
    from financeproject.core.coicop import SHORT_NAMES

    return f"{code} {SHORT_NAMES[code]}" if code[0].isdigit() else SHORT_NAMES[code]


def _points(value: float | None, sign: bool = False) -> str:
    """A change in points of a percentage: 0.0123 → '1.2' ('+1.2' with ``sign``)."""
    if value is None:
        return "—"
    return f"{value * 100:+.1f}" if sign else f"{value * 100:.1f}"


@app.command("inflation")
@guarded
def inflation(
    ctx: typer.Context,
    month: Annotated[Optional[str], typer.Option(help="YYYY-MM (default: the last month the CPI's groups reach)")] = None,
    months: Annotated[int, typer.Option(help="How many months of the change over twelve months to list")] = 12,
) -> None:
    """Your inflation: prices as your own spending weighs them, next to the CPI's, and the groups behind the gap."""
    from financeproject.core.dates import parse_month
    from financeproject.reports.basket import NOTES, note_fields, personal_inflation

    with ledger(ctx) as s:
        r = personal_inflation(s, parse_month(month) if month else None)
    gap = r.change - r.cpi_change
    console.print(
        f"[bold]Your inflation[/] over the 12 months to {month_label(r.month)}: [bold]{_pct(r.change)}[/]; the CPI's "
        f"{_pct(r.cpi_change)} ({_points(gap, True)} points)"
    )
    t = table("Group", "Your weight>", "CPI's weight>", "Prices>", "Your part>", "CPI's part>")
    for row in r.rows:
        t.add_row(
            _group_name(row.group), _pct(row.yours), _pct(row.cpi), _pct(row.change), _points(row.yours_part),
            _points(row.cpi_part),
        )
    t.add_section()
    known = all(row.cpi_part is not None for row in r.rows if row.group != "cpi")
    t.add_row(
        "[bold]Total[/]", "100.0 %", "100.0 %" if known else "", "", f"[bold]{_points(r.change)}[/]",
        f"[bold]{_points(sum(row.cpi_part or 0.0 for row in r.rows))}[/]" if known else "—",
    )
    console.print(t)
    if months > 0:
        series = table("Month", "Yours>", "CPI>", "Gap, points>")
        for m in r.months[-months:]:
            mark = " [dim]*[/]" if m < add_months(r.first, 12) else ""
            series.add_row(f"{month_label(m)}{mark}", _pct(r.yours[m]), _pct(r.cpi[m]), _points(r.yours[m] - r.cpi[m], True))
        console.print(series)
    for code, args in r.notes:
        console.print(f"[yellow]Note:[/] {escape(NOTES[code].format(**note_fields(args, _pct)))}")
    source = "the copy shipped with the program" if r.source == "bundled" else "finance price update"
    console.print(
        "[dim]* Over months before the ledger's first: your basket priced back. Weights: shares of spending carried to "
        "the prices of the December before; the index is chained every December, as TÜİK's (docs/METHOD.md §36). "
        "Prices: the change of the group's prices over the 12 months. Parts: points of the change, adding up to it. "
        f"Prices of the groups: TÜİK, through the Ministry of Treasury and Finance ({source}), to {r.last:%Y-%m}. See "
        "the categories: finance basket.[/]"
    )


@basket_app.callback(invoke_without_command=True)
@guarded
def basket(
    ctx: typer.Context,
    month: Annotated[Optional[str], typer.Option(help="YYYY-MM: the basket of that month's year")] = None,
) -> None:
    """The categories of your spending and the group of the CPI each is priced by: chosen, or told from its name."""
    if ctx.invoked_subcommand is not None:
        return
    from financeproject.core.coicop import CHOICES
    from financeproject.core.dates import parse_month
    from financeproject.reports.basket import personal_inflation

    with ledger(ctx) as s:
        r = personal_inflation(s, parse_month(month) if month else None)
    b = r.basket
    console.print(
        f"[bold]Your basket of {b.year}[/] · spending of {b.months[0]:%Y-%m} – {b.months[-1]:%Y-%m} ({len(b.months)} months)"
    )
    t = table("Category", "Group", "How", "Spent>", "Share>")
    for c in r.categories:
        how = "chosen" if c.chosen else "not known" if c.group == "cpi" else "from its name"
        t.add_row(escape(c.path), _group_name(c.group), how, money(c.spent), _pct(c.share))
    t.add_section()
    t.add_row("[bold]Total[/]", "", "", f"[bold]{money(r.spent)}[/]", "100.0 %")
    console.print(t)
    console.print(
        "[dim]Change one: finance basket set CATEGORY GROUP, the group as "
        + ", ".join(_group_name(code) if code[0].isdigit() else code for code in CHOICES)
        + " ('cpi': moves with the CPI as a whole; 'none': not in the basket). Its subcategories follow it.[/]"
    )


@basket_app.command("set")
@guarded
def basket_set(
    ctx: typer.Context,
    category: Annotated[str, typer.Argument(help="An expense category, or a name above some (a unique part will do)")],
    group: Annotated[str, typer.Argument(help="01 … 13, a word of the group's name, 'cpi' or 'none'")],
) -> None:
    """Price a category's spending, and its subcategories', by a group of the CPI."""
    from financeproject.reports.basket import choose_group

    with ledger(ctx) as s:
        path, code = choose_group(s, category, group)
    console.print(f"[green]{escape(path)}: {_group_name(code)}[/]")


@basket_app.command("reset")
@guarded
def basket_reset(
    ctx: typer.Context,
    category: Annotated[str, typer.Argument(help="An expense category")],
) -> None:
    """Let a category's group be told from its name again (or come from a category above it that has one)."""
    from financeproject.core.coicop import group_of
    from financeproject.reports.basket import choose_group, chosen_groups

    with ledger(ctx) as s:
        path, _ = choose_group(s, category, None)
        code, chosen = group_of(path, chosen_groups(s))
    how = "from the category above it" if chosen else "from its name"
    console.print(f"[green]{escape(path)}: {how}, {_group_name(code)}[/]")


STATUS_MARKS = {"ok": "[green]ok[/]", "tight": "[yellow]tight[/]", "over": "[red]over[/]"}


@budget_app.callback(invoke_without_command=True)
@guarded
def budget(
    ctx: typer.Context,
    month: Annotated[Optional[str], typer.Option(help="YYYY-MM (default: this month, to today)")] = None,
) -> None:
    """This month's budgets: each one's amount, what it spent and what is left, and the spending without a budget."""
    if ctx.invoked_subcommand is not None:
        return
    from financeproject.core.dates import parse_month
    from financeproject.reports.budgets import budget_report, budget_rows

    with ledger(ctx) as s:
        r = budget_report(s, parse_month(month) if month else None)
        some = bool(budget_rows(s))
    if not r.lines and some:
        console.print(f"No budget in {r.month:%Y-%m}: your budgets begin in a later month (finance budget list).")
    elif not r.lines:
        console.print("No budgets yet. Set one: finance budget set CATEGORY AMOUNT (suggestions: finance budget suggest).")
    else:
        title = f"{month_label(r.month)}, to {r.today}" if r.current else month_label(r.month)
        console.print(f"[bold]Budgets[/] · {title}")
        carried = any(line.row.carry for line in r.lines)
        coming = any(line.coming for line in r.lines)
        heads = ["Category", "Budget>", *(["Carried>"] if carried else []), "Spent>", "Left>"]
        t = table(*heads, *(["To come>"] if coming else []), "Status")
        for line in r.lines:
            follows = "" if line.row.follows == "prices" else " [dim](fixed)[/]"
            t.add_row(
                escape(line.path) + follows, money(line.budget, 0),
                *([money(line.carried, 0) if line.row.carry else ""] if carried else []),
                money(line.spent, 0), money(line.left, 0),
                *([money(line.still_to_come, 0) if line.coming else ""] if coming else []), STATUS_MARKS[line.status],
            )
        t.add_section()
        t.add_row(
            "[bold]Total[/]", f"[bold]{money(sum(line.budget for line in r.lines), 0)}[/]",
            *([f"[bold]{money(sum(line.carried for line in r.lines), 0)}[/]"] if carried else []),
            f"[bold]{money(r.spent, 0)}[/]", f"[bold]{money(r.left, 0)}[/]",
            *([f"[bold]{money(sum(line.still_to_come for line in r.lines), 0)}[/]"] if coming else []), "",
        )
        console.print(t)
    if r.unbudgeted:
        u = table("Without a budget", "Spent>")
        for path, value in r.unbudgeted:
            u.add_row(escape(path), money(value, 0))
        console.print(u)
    if not r.lines:
        return
    console.print(
        "[dim]A budget follows the prices of its category's group of the CPI (finance basket), held at "
        f"{r.prices_last:%Y-%m}, unless it is fixed. Spending counts toward the budget of its deepest category that has "
        "one." + (" To come: recurring payments still expected this month." if r.current else "") + " docs/METHOD.md §37.[/]"
    )


@budget_app.command("set")
@guarded
def budget_set(
    ctx: typer.Context,
    category: Annotated[str, typer.Argument(help="An expense category, or a name above some (a unique part will do)")],
    amount_text: Annotated[str, typer.Argument(metavar="AMOUNT", help="A month, in lira of the first month's prices")],
    start: Annotated[Optional[str], typer.Option("--from", help="YYYY-MM, the first month (default: this month)")] = None,
    fixed: Annotated[bool, typer.Option("--fixed", help="Stay the same in lira instead of following prices")] = False,
    carry: Annotated[bool, typer.Option("--carry", help="Carry what is left, or overspent, to the next month")] = False,
    note: Annotated[Optional[str], typer.Option(help="A note")] = None,
) -> None:
    """Set a category's monthly budget from a month on (a later month changes it from then)."""
    from financeproject.core.dates import parse_month
    from financeproject.reports.budgets import FIXED, PRICES, set_budget

    first = parse_month(start) if start else month_start(date.today())
    with ledger(ctx) as s:
        path, row = set_budget(s, category, amount(amount_text), first, FIXED if fixed else PRICES, carry, note)
        how = "fixed" if fixed else "following its prices"
        console.print(
            f"[green]{escape(path)}: {money(row.amount, 0)} a month from {first:%Y-%m}, {how}"
            + (", carrying over" if carry else "") + "[/]"
        )


@budget_app.command("remove")
@guarded
def budget_remove(
    ctx: typer.Context,
    category: Annotated[str, typer.Argument(help="The category of the budget")],
) -> None:
    """Remove a category's budget, all its months."""
    from financeproject.reports.budgets import remove_budget

    with ledger(ctx) as s:
        path, n = remove_budget(s, category)
    console.print(f"[green]{escape(path)}: budget removed ({n} row{'s' if n != 1 else ''}).[/]")


@budget_app.command("list")
@guarded
def budget_list(ctx: typer.Context) -> None:
    """Every budget and its changes."""
    from financeproject.reports.budgets import budget_rows

    with ledger(ctx) as s:
        rows = budget_rows(s)
        t = table("Category", "From", "A month>", "Follows", "Carries", "Note")
        for path, items in rows.items():
            for row in items:
                t.add_row(
                    escape(path), f"{row.start:%Y-%m}", money(row.amount, 0), row.follows, "yes" if row.carry else "",
                    escape(row.note or ""),
                )
    if not rows:
        console.print("No budgets yet.")
        return
    console.print(t)


@budget_app.command("suggest")
@guarded
def budget_suggest(
    ctx: typer.Context,
    months: Annotated[int, typer.Option(help="Whole months of spending to look at")] = 12,
    depth: Annotated[int, typer.Option(help="Category depth: 2 = Expenses:Food, 3 = Expenses:Food:Groceries")] = 2,
) -> None:
    """Budgets from what each category spent a month, in today's prices of its group."""
    from financeproject.reports.budgets import suggestions

    if months < 1 or depth < 2:
        raise FinanceError("--months is at least 1 and --depth at least 2.")
    with ledger(ctx) as s:
        found = suggestions(s, months=months, depth=depth)
    if not found:
        console.print("No whole month of spending yet.")
        return
    t = table("Category", "Average>", "Typical>", "Months>", "Suggested>", "", "Now>")
    for g in found:
        t.add_row(
            escape(g.path), money(g.mean, 0), money(g.median, 0), f"{g.spent_in} of {g.months}", money(g.suggested, 0),
            "carry over" if g.carry else "", money(g.now, 0) if g.now is not None else "",
        )
    console.print(t)
    console.print(
        "[dim]A month's spending in today's prices of the category's group. Typical: the median month. Months: those "
        "with spending, of the whole months looked at. Suggested: the average rounded up, so that a year of budgets "
        "covers a year of spending. Spending that comes in lumps (the typical month under half the average) is best "
        "budgeted with --carry. Now: this month's budget, without what it carried. Set one: finance budget set CATEGORY "
        "AMOUNT.[/]"
    )


GOAL_MARKS = {
    "likely": "[green]likely[/]", "possible": "[yellow]possible[/]", "unlikely": "[red]unlikely[/]",
    "reached": "[green]reached[/]", "missed": "[red]missed[/]", "covered": "[green]covered[/]", "": "",
}


@goal_app.callback(invoke_without_command=True)
@guarded
def goal(
    ctx: typer.Context,
    on: OnOption = None,
    draws: Annotated[int, typer.Option(help="Futures simulated (100 to 5,000)")] = 1000,
) -> None:
    """The goals: what is there for each now, what each needs a month, and the chance of reaching it by its month."""
    if ctx.invoked_subcommand is not None:
        return
    from financeproject.reports.goals import NOTES, SAVINGS, goal_report
    from financeproject.reports.scenario import note_text

    with ledger(ctx) as s:
        r = goal_report(s, day(on), draws=draws)
    if not r.lines:
        console.print("No goals yet. Add one: finance goal add NAME AMOUNT --by YYYY-MM")
        return
    console.print(
        f"[bold]Goals[/] · {r.today} · savings {money(r.now['savings'], 0)} TRY, net worth {money(r.now['worth'], 0)} TRY"
    )
    t = table("Goal", "By", "Amount>", "There now>", "", "A month>", "Chance>", "Half reach it by", "")
    for line in r.lines:
        g = line.goal
        name = escape(g.name) + ("" if g.counts == SAVINGS else " [dim](net worth)[/]")
        t.add_row(
            name, f"{g.due:%Y-%m}", money(line.amount, 0), money(line.have, 0), _pct(line.share, 0),
            money(line.needed, 0) if line.months >= 0 else "", _pct(line.chance, 0) if line.chance is not None else "",
            f"{line.when:%Y-%m}" if line.when else ("later" if line.chance is not None else ""), GOAL_MARKS[line.status],
        )
    console.print(t)
    if r.error:
        console.print(f"[yellow]No futures: {escape(r.error)}[/]")
    else:
        growth = r.growth["savings"]
        console.print(
            f"A steady {money(r.steady, 0)} a month in today's prices reaches every goal by its month. In the middle of "
            f"the {r.draws:,} futures savings {'grow' if growth >= 0 else 'fall'} {money(abs(growth), 0)} a month, to "
            f"{r.last:%Y-%m}."
        )
    for n in r.warnings:
        console.print(f"[yellow]{escape(note_text(n.code, n.args))}[/]")
    for code in r.notes:
        console.print(f"[dim]{NOTES[code].format(months=r.months)}[/]")
    console.print(
        "[dim]Amounts are in today's prices: they grow with the CPI from the day they were set. Goals are reached in "
        "the order of their months: the money of an earlier goal is not counted again for a later one. Savings: cash, "
        "deposits, foreign currency, gold, funds and shares, less the debt of cards and overdrafts. The futures are "
        "those of finance scenario. docs/METHOD.md §38.[/]"
    )


@goal_app.command("add")
@guarded
def goal_add(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Its name; a goal of the same name is changed")],
    amount_text: Annotated[str, typer.Argument(metavar="AMOUNT", help="In today's prices")],
    by: Annotated[str, typer.Option("--by", help="YYYY-MM: it is due by the month's end")],
    worth: Annotated[bool, typer.Option("--worth", help="Count the net worth, not the savings")] = False,
    note: Annotated[Optional[str], typer.Option(help="A note")] = None,
) -> None:
    """Add a goal, or change the one of that name."""
    from financeproject.core.dates import parse_month
    from financeproject.reports.goals import SAVINGS, WORTH, set_goal

    with ledger(ctx) as s:
        row, new = set_goal(s, name, amount(amount_text), parse_month(by), WORTH if worth else SAVINGS, note)
        console.print(
            f"[green]Goal {'added' if new else 'changed'}: {escape(row.name)}, {money(row.amount, 0)} in today's "
            f"prices by {row.due:%Y-%m}.[/]"
        )


@goal_app.command("remove")
@guarded
def goal_remove(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Its name, or a part of it no other goal has")],
) -> None:
    """Remove a goal."""
    from financeproject.reports.goals import remove_goal

    with ledger(ctx) as s:
        removed = remove_goal(s, name)
    console.print(f"[green]Goal removed: {escape(removed)}.[/]")


@goal_app.command("list")
@guarded
def goal_list(ctx: typer.Context) -> None:
    """Every goal as it was set."""
    from financeproject.reports.goals import goal_rows

    with ledger(ctx) as s:
        rows = goal_rows(s)
        t = table("Goal", "By", "Amount>", "In prices of", "Counts", "Note")
        for g in rows:
            t.add_row(
                escape(g.name), f"{g.due:%Y-%m}", money(g.amount, 0), str(g.priced), g.counts, escape(g.note or ""),
            )
    if not rows:
        console.print("No goals yet.")
        return
    console.print(t)


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
