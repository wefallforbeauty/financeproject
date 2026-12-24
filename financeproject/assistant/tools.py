"""What an assistant can ask the ledger.

Every function in :data:`TOOLS` is a tool of the MCP server: its docstring and the descriptions of its parameters are
all an assistant knows about it, and the assistant reads its result as JSON. Therefore

- sums, averages, shares and differences are worked out here, not left to a model;
- amounts are numbers of lira unless a currency stands next to them, and percentages say so in their names;
- what a figure leaves out is said in ``notes``;
- what is empty is left out.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject import config
from financeproject.core.dates import add_months, month_start, parse_month
from financeproject.core.kinds import (
    ASSET,
    BALANCE_SHEET_TYPES,
    EXPENSE,
    INCOME,
    KINDS,
    LIABILITY,
)
from financeproject.core.text import fold
from financeproject.errors import FinanceError
from financeproject.ledger.accounts import owner_name
from financeproject.ledger.models import Account, Person, Posting, Transaction
from financeproject.ledger.queries import (
    find_transactions,
    movements,
    transaction_date_range,
)
from financeproject.reports.context import load_market_data
from financeproject.reports.income import truncate

LIRA = "TRY"
MOST_ROWS = 200
MOST_MONTHS = 36
DETAILS = 8
"""How many accounts or categories of a flow are named; the rest are added up."""


@dataclass(frozen=True)
class Ledger:
    """The open ledger a tool reads."""

    session: Session
    path: Path
    today: date


# --------------------------------------------------------------------------- figures


def number(value, places: int = 2) -> float | int | None:
    """A figure for JSON: rounded, whole when ``places`` is 0; ``None`` for what is not known."""
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), places) + 0.0 if places else round(float(value))


def percent(fraction, places: int = 1) -> float | None:
    return None if fraction is None else number(100 * float(fraction), places)


def tidy(**fields) -> dict:
    """The fields that say something: ``None``, ``False`` and what is empty are left out; a zero is not."""
    return {k: v for k, v in fields.items() if v is not None and v is not False and v not in ("", [], {}, ())}


def _money(value, places: int = 2) -> str:
    return f"{value:.{places}f}"


def _share(fraction, places: int = 0) -> str:
    return f"{100 * fraction:.{places}f} %"


def _month(m: date) -> str:
    return f"{m:%Y-%m}"


def _parse_month(text: str | None) -> date | None:
    return parse_month(text) if text else None


def _currency(code: str) -> str | None:
    """A currency is named only when it is not the lira."""
    return None if code == LIRA else code


def _most(parts: dict[str, Decimal], count: int = DETAILS) -> dict[str, float]:
    """The largest of ``parts``, either way, and the sum of the others."""
    ranked = sorted(parts.items(), key=lambda kv: (-abs(kv[1]), kv[0]))
    out = {name: number(value) for name, value in ranked[:count] if value}
    if rest := ranked[count:]:
        out[f"{len(rest)} others"] = number(sum(value for _, value in rest))
    return out


Month = Annotated[str | None, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")]


# --------------------------------------------------------------------------- the ledger


def overview(ledger: Ledger) -> dict:
    """Where the household stands today; start here. Net worth, money usable within a week, debts, the income and
    spending of this month so far and of last month, what needs attention, and the days the ledger covers."""
    from financeproject.reports.balance_sheet import build_balance_sheet
    from financeproject.reports.income import income_statement

    s, today = ledger.session, ledger.today
    market = load_market_data(s)
    sheet = build_balance_sheet(s, today, market=market)
    first, last = transaction_date_range(s)
    this = month_start(today)
    before = add_months(this, -1)
    flows = income_statement(s, before, this, depth=1, market=market, end=today)
    worth, net = sheet.net_worth, sheet.net_worth.net
    return tidy(
        today=today,
        ledger=tidy(
            first_entry=first, last_entry=last, people=list(s.scalars(select(Person.name).order_by(Person.name))),
            made_up="This is the demo household; nobody's real money." if _is_demo(ledger.path) else None,
        ),
        net_worth=tidy(
            lira=number(net.try_), assets=number(worth.assets), debts=number(worth.liabilities), usd=number(net.usd),
            gold_grams=number(net.gold_g),
        ),
        usable_within_a_week=number(sheet.liquidity.liquid_assets),
        cards_and_other_short_term_debts=number(sheet.liquidity.short_term_debt),
        months=[
            tidy(
                month=_month(m), so_far_to=today if m == this else None, income=number(flows.total_income(m)),
                spending=number(flows.total_expenses(m)), saved=number(flows.net(m)),
                savings_rate_percent=percent(flows.savings_rate(m)),
            )
            for m in (before, this)
        ],
        needs_attention=_attention(ledger, worth),
    )


def _is_demo(path: Path) -> bool:
    return path.resolve() == config.demo_db_path().resolve()


def _attention(ledger: Ledger, worth) -> list[str]:
    from financeproject.ingest import drafts
    from financeproject.reports.alerts import alerts

    out = []
    if waiting := drafts.waiting(ledger.path):
        out.append(f"Statements read by an assistant that wait for the user: {len(waiting)} (tool: drafts).")
    return out + [_alert(a.code, a.params) for a in alerts(ledger.session, worth, ledger.today)]


def _alert(code: str, p: dict) -> str:
    match code:
        case "no_accounts":
            return "The ledger has no accounts yet."
        case "no_transactions":
            return "The ledger has no transactions yet."
        case "bank_difference":
            return f"{p['account']}: the ledger differs from the bank's statement of {p['on']} by {_money(p['difference'])}."
        case "uncategorized":
            return f"Transactions without a category: {p['count']} (transactions with uncategorized=true)."
        case "unusual":
            return f"Payments of the last 30 days that stand out: {p['count']} (tool: unusual_payments)."
        case "missing_price":
            return f"Left out of the net worth, for they have no price: {', '.join(p['accounts'])}."
        case "stale_price":
            return f"Valued with a price older than a week: {', '.join(p['accounts'])}."
    return code


def accounts(
    ledger: Ledger, closed: Annotated[bool, Field(description="Also the closed ones")] = False,
) -> dict:
    """The bank accounts, cards, cash, investments, property and debts, with what is in each today. The balance of a
    debt is what is owed, a positive number."""
    from financeproject.reports.balance_sheet import build_balance_sheet

    s, today = ledger.session, ledger.today
    sheet = build_balance_sheet(s, today)
    held = defaultdict(list)
    for v in (*sheet.assets, *sheet.liabilities):
        held[v.position.account_id].append(v)
    kept = {ASSET: [], LIABILITY: []}
    stmt = select(Account).where(Account.type.in_(BALANCE_SHEET_TYPES)).order_by(Account.path)
    for a in s.scalars(stmt):
        if a.closed_on is not None and not closed:
            continue
        sign = -1 if a.type == LIABILITY else 1
        holdings = [
            tidy(
                currency=v.position.commodity, balance=number(sign * v.position.quantity, 4),
                in_lira=None if v.position.commodity == LIRA or v.value is None else number(sign * v.value),
                price_of=v.price.date if v.stale else None,
            )
            for v in held[a.id]
        ] or [tidy(currency=a.commodity_code, balance=0.0)]
        kept[a.type].append(
            tidy(
                account=a.path, kind=KINDS[a.kind].label if a.kind in KINDS else a.kind, owner=owner_name(a),
                institution=a.institution, closed_on=a.closed_on,
                **(holdings[0] if len(holdings) == 1 else {"holds": holdings}),
            )
        )
    return tidy(today=today, assets=kept[ASSET], debts=kept[LIABILITY])


def categories(ledger: Ledger) -> dict:
    """The names of the spending and income categories: to search transactions by, or to suggest one in
    draft_statement."""
    found = {EXPENSE: [], INCOME: []}
    stmt = select(Account).where(Account.type.in_((EXPENSE, INCOME)), Account.closed_on.is_(None)).order_by(Account.path)
    for a in ledger.session.scalars(stmt):
        found[a.type].append(a.path)
    return {"spending": found[EXPENSE], "income": found[INCOME]}


def _under(session: Session, name: str, types: tuple[str, ...], tool: str) -> list[Account]:
    """The accounts a name means: the one of this path, or every one at or below a segment of this name. ``tool`` lists
    them all."""
    key = fold(name).strip(":")
    every = [a for a in session.scalars(select(Account).order_by(Account.path)) if a.type in types]
    found = [a for a in every if key and f":{key}:" in f":{fold(a.path)}:"]
    several = len({a.type for a in found}) > 1
    if not found:
        found = [a for a in every if key and key in fold(a.path)]
        several = len(found) > 1
    if not found:
        raise FinanceError(f"There is no {name!r}. The tool {tool} lists the names.")
    if several:
        raise FinanceError(f"{name!r} can mean more than one: {', '.join(a.path for a in found[:10])}.")
    return found


def transactions(
    ledger: Ledger,
    text: Annotated[str | None, Field(description="In the payee, the description or the note; or an amount")] = None,
    account: Annotated[str | None, Field(description="Of this account or card (its name, or a part of its path)")] = None,
    category: Annotated[str | None, Field(description="In this category and those below it")] = None,
    first_day: date | None = None,
    last_day: date | None = None,
    uncategorized: Annotated[bool, Field(description="Only those without a category")] = False,
    order: Literal["newest", "largest"] = "newest",
    limit: Annotated[int, Field(ge=1, le=MOST_ROWS)] = 50,
    offset: Annotated[int, Field(ge=0, description="How many to skip, for the next page")] = 0,
) -> dict:
    """Search the transactions. Money out is negative. The totals are of everything found, not only of the rows shown,
    so there is no need to add rows up; a transfer between the household's own accounts is in them only when ``account``
    is given."""
    s = ledger.session
    among, chosen = [], []
    if account:
        among.append([a.id for a in _under(s, account, BALANCE_SHEET_TYPES, "accounts")])
    if category:
        chosen = _under(s, category, (EXPENSE, INCOME), "categories")
        among.append([a.id for a in chosen])
    filters = {"text": text, "start": first_day, "end": last_day, "uncategorized": uncategorized, "among": among}
    rows, count = find_transactions(s, **filters, limit=limit, offset=offset, largest=order == "largest")
    out = tidy(found=count, shown=len(rows))
    if chosen:
        spending = chosen[0].type == EXPENSE
        moved = movements(s, among[-1], **filters)
        net = {code: number(came - left if spending else left - came) for code, (left, came) in moved.items()}
        out |= tidy(
            total={"spent" if spending else "received": net},
            categories=[a.path for a in chosen] if len(chosen) > 1 else chosen[0].path,
        )
    else:
        moved = movements(s, among[0] if account else None, **filters)
        out |= tidy(total={
            code: tidy(out=number(left) if left else None, into=number(came) if came else None)
            for code, (left, came) in moved.items() if left or came
        })
    out["transactions"] = [_transaction(s.get(Transaction, row.id)) for row in rows]
    return out


def _transaction(tx: Transaction) -> dict:
    sheet = [p for p in tx.postings if p.account.type in BALANCE_SHEET_TYPES]
    other = [p for p in tx.postings if p.account.type in (EXPENSE, INCOME)]

    def leg(p: Posting, sign: int = 1) -> dict:
        return tidy(name=p.account.path, amount=number(sign * p.amount, 4), currency=_currency(p.commodity_code))

    simple = len(sheet) == 1
    return tidy(
        id=tx.id, date=tx.date, payee=tx.payee, description=tx.description if tx.description != tx.payee else None,
        amount=number(sheet[0].amount, 4) if simple else None,
        currency=_currency(sheet[0].commodity_code) if simple else None,
        account=sheet[0].account.path if simple else None,
        accounts=None if simple else [leg(p) for p in sorted(sheet, key=lambda p: p.amount)],
        category=other[0].account.path if len(other) == 1 else None,
        categories=[leg(p, -1) for p in sorted(other, key=lambda p: -abs(p.amount))] if len(other) > 1 else None,
        note=tx.note,
    )


# --------------------------------------------------------------------------- income, spending, net worth


def income_and_spending(
    ledger: Ledger,
    first_month: Month = None,
    last_month: Month = None,
    prices: Annotated[
        Literal["as_paid", "of_today"],
        Field(description="of_today: the amounts of earlier months are raised with the CPI, to compare months fairly"),
    ] = "as_paid",
    detail: Annotated[
        int, Field(ge=1, le=4, description="Levels of the category names: 2 is Expenses:Food, 3 Expenses:Food:Groceries")
    ] = 2,
) -> dict:
    """Income and spending by category and month, with totals, monthly averages and savings rates. Default: the last six
    months."""
    from financeproject.reports.income import income_statement

    s, today = ledger.session, ledger.today
    this = month_start(today)
    last = _parse_month(last_month) or this
    first = _parse_month(first_month) or add_months(last, -5)
    begins, _ = transaction_date_range(s)
    if begins is None:
        raise FinanceError("The ledger has no transactions yet.")
    first = max(first, month_start(begins))
    if last < first or first > this:
        raise FinanceError(f"There are no months to show; the ledger begins on {begins}.")
    last = min(last, this)
    r = income_statement(s, first, last, detail, "real" if prices == "of_today" else "try", end=today)
    if len(r.months) > MOST_MONTHS:
        raise FinanceError(f"Ask for at most {MOST_MONTHS} months at a time.")
    whole = [m for m in r.months if m != this] or r.months

    def rows(table) -> list[dict]:
        return [
            tidy(
                category=name, total=number(total), average_a_month=number(sum(table[name].get(m, 0) for m in whole) / len(whole)),
                by_month={_month(m): number(table[name][m]) for m in r.months if table[name].get(m)},
            )
            for name, total in r.totals(table).items()
        ]

    base = load_market_data(s).base_month if prices == "of_today" else None
    return tidy(
        prices=f"lira of {_month(base)}" if base else "lira of the day of each payment",
        months=[
            tidy(
                month=_month(m), income=number(r.total_income(m)), spending=number(r.total_expenses(m)), saved=number(r.net(m)),
                savings_rate_percent=percent(r.savings_rate(m)),
            )
            for m in r.months
        ],
        together=tidy(
            income=number(r.total_income()), spending=number(r.total_expenses()), saved=number(r.net()),
            savings_rate_percent=percent(r.savings_rate()),
        ),
        spending=rows(r.expenses),
        income=rows(r.income),
        notes=[
            *([f"{_month(this)} is not over; the averages leave it out."] if this in r.months and len(whole) < len(r.months) else []),
            *([f"The ledger begins on {begins}."] if month_start(begins) == first and begins.day > 1 else []),
            *([f"{len(r.unvalued)} entries had no price on their day and are left out."] if r.unvalued else []),
        ],
    )


def net_worth(
    ledger: Ledger, months: Annotated[int, Field(ge=1, le=120, description="How many months back")] = 12,
) -> dict:
    """What the household owns less what it owes: at the end of each month, in lira, lira of constant prices, dollars and
    grams of gold; and what it is made of today."""
    from financeproject.core.valuation import group_values
    from financeproject.reports.balance_sheet import build_balance_sheet
    from financeproject.reports.networth import networth_series

    s, today = ledger.session, ledger.today
    begins, _ = transaction_date_range(s)
    if begins is None:
        raise FinanceError("The ledger has no transactions yet.")
    market = load_market_data(s)
    start = max(add_months(month_start(today), -months), month_start(begins))
    frame = networth_series(s, start, today, "month", market=market)
    sheet = build_balance_sheet(s, today, market=market)

    def made_of(valued) -> dict[str, float]:
        kinds = group_values(valued, lambda p: KINDS[p.kind].label if p.kind in KINDS else str(p.kind))
        return {str(k): number(abs(v)) for k, v in sorted(kinds.items(), key=lambda kv: -abs(kv[1])) if v}

    return tidy(
        by_month=[
            tidy(
                day=row.date, lira=number(row.nominal_try, 0), lira_of_constant_prices=number(row.real_try, 0),
                usd=number(row.usd, 0), gold_grams=number(row.gold_g, 1),
            )
            for row in frame.itertuples()
        ],
        constant_prices_of=_month(market.base_month) if market.base_month else None,
        today=tidy(
            assets=made_of(sheet.assets), debts=made_of(sheet.liabilities),
            by_owner={k: number(v) for k, v in sheet.by_owner.items()} if len(sheet.by_owner) > 1 else None,
        ),
        notes=[
            *([f"Left out, for they have no price: {', '.join(sheet.net_worth.missing)}."] if sheet.net_worth.missing else []),
            *([f"Valued with a price older than a week: {', '.join(sheet.net_worth.stale)}."] if sheet.net_worth.stale else []),
        ],
    )


UNITS = {"lira": "try", "lira_of_constant_prices": "real", "usd": "usd", "gold_grams": "gold"}
FLOWS = {
    "income": "income", "expenses": "spending", "exchange": "lost or gained when exchanging", "opening": "accounts added to the ledger",
    "equity": "corrections", "investing": "moved from or into other assets", "cards": "card payments", "loans": "loans taken or paid back",
}


def what_changed(
    ledger: Ledger,
    first_day: date,
    last_day: date,
    of: Annotated[Literal["net_worth", "cash"], Field(description="cash: the money usable the same day")] = "net_worth",
    unit: Literal["lira", "lira_of_constant_prices", "usd", "gold_grams"] = "lira",
) -> dict:
    """Why the net worth, or the cash, changed from the morning of the first day to the end of the last: what came in, what
    was spent and on what, and what prices and exchange rates did to what is owned. The parts add up to the change."""
    from financeproject.reports.change import cash_change, networth_change

    change = networth_change if of == "net_worth" else cash_change
    d = change(ledger.session, first_day - timedelta(days=1), min(last_day, ledger.today), UNITS[unit])
    flows = {}
    for name, total in d.flows.items():
        if not total:
            continue
        parts: dict[str, Decimal] = defaultdict(Decimal)
        for path, value in d.details.get(name, {}).items():
            parts[truncate(path, 2 if name in ("income", "expenses") else None)] += value
        named = len(parts) > 1 and name != "exchange"
        flows[FLOWS.get(name, name)] = tidy(total=number(total), of_it=_most(parts) if named else None)
    return tidy(
        of=of.replace("_", " "), unit=unit.replace("_", " "), at_the_start=number(d.start_value), at_the_end=number(d.end_value),
        change=number(d.change), flows=flows,
        prices_and_exchange_rates=tidy(total=number(d.revaluation_total), of_it=_most(d.revaluation)) if d.revaluation else None,
        notes=[f"Left out, for they had no price on a day that needed one: {', '.join(d.unvalued)}."] if d.unvalued else [],
    )


# --------------------------------------------------------------------------- the week, the month, what comes


def _coming(u) -> dict:
    return tidy(
        date=u.on, what=u.label, amount=number(u.direction * u.amount), currency=_currency(u.commodity), note=u.note,
    )


def _finding(f) -> dict:
    from financeproject.reports.anomalies import WHAT, label_of, what

    code, fields = what(f, _money, _share)
    return tidy(
        date=f.on, payee=f.label, amount=number(f.direction * f.amount), currency=_currency(f.commodity), category=f.category,
        what=label_of(f), why=WHAT[code].format(**fields), transaction=f.transaction_id,
    )


def summary(
    ledger: Ledger,
    of: Literal["week", "month"] = "week",
    day: Annotated[date | None, Field(description="Any day of it (default: the last one that is over)")] = None,
) -> dict:
    """A week (Monday to Sunday) or a month in short: what came in and was spent, how that compares with an average one
    and which categories made the difference, regular payments, what is missing or stands out, budgets, the change of the
    net worth, and what comes next."""
    from financeproject.reports.budgets import OK
    from financeproject.reports.summary import (
        AHEAD,
        OUTLOOK_DAYS,
        WEEK,
        last_whole,
        period_of,
    )
    from financeproject.reports.summary import summary as report

    period = period_of(of, day, ledger.today) if day else last_whole(of, ledger.today)
    r = report(ledger.session, period)
    c, p = r.comparison, r.period
    compared = None
    if c is not None:
        more = c.difference >= 0
        compared = tidy(
            what="the everyday spending" if of == WEEK else "the spending", now=number(c.now, 0),
            average=number(c.average, 0), difference=number(c.difference, 0), earlier_ones_compared=c.count,
            **{"more_than_in" if more else "less_than_in": c.beyond},
            prices=f"earlier ones raised with the CPI to {_month(r.prices_to)}" if r.prices_to else None,
            made_the_difference=[
                tidy(
                    category=part.key, now=number(part.now, 0), average=number(part.average, 0), difference=number(part.difference, 0),
                    paid_to={name: number(v) for name, v, _ in r.behind.get(part.key, [])[:3]},
                )
                for part in c.parts[:DETAILS] if round(part.difference)
            ],
        )

    def paid(rows) -> list[dict]:
        return [
            tidy(
                date=x.on, payee=x.label, category=x.category, amount=number(x.amount),
                counted_as_spending=number(x.cost) if x.cost != x.amount else None,
            )
            for x in rows
        ]

    count, value = r.uncategorized
    ahead = [_coming(u) for u in r.coming] + [
        tidy(date=k.on, what=f"{k.label}: card bill", amount=number(k.amount), note="so far" if k.more else "statement closed")
        for k in r.bills
    ]
    return tidy(
        **{of: f"{p.start} to {p.last}"}, so_far_to=p.end if p.partial else None,
        income=number(r.income), spending=number(r.spending), saved=number(r.saved),
        savings_rate_percent=percent(r.saved / r.income) if of != WEEK and r.income > 0 else None,
        everyday_spending=number(r.everyday), regular_payments_total=number(r.spending - r.everyday),
        income_from={k: number(v) for k, v in r.income_by[:DETAILS]},
        **{f"compared_with_an_average_{of}": compared},
        regular_payments=paid(r.regular), largest_everyday_payments=paid(r.largest),
        expected_but_not_in_the_ledger=[_coming(u) for u in r.missing],
        stands_out=[_finding(f) for f in r.unusual.findings] if r.unusual else None,
        budgets=tidy(
            month=_month(r.budgets.month), not_within=[_budget(line) for line in r.budgets.lines if line.status != OK],
            within=sum(1 for line in r.budgets.lines if line.status == OK),
        ) if r.budgets else None,
        cash=tidy(
            at_the_end=number(r.cash.end_value), change=number(r.cash.change),
            of_it=tidy(**{
                **{FLOWS.get(name, name): number(total) for name, total in r.cash.flows.items() if total},
                "exchange rates": number(r.cash.revaluation_total) or None,
            }),
        ),
        net_worth=tidy(
            at_the_end=number(r.worth.end_value), change=number(r.worth.change), by_prices_and_exchange_rates=number(r.worth.revaluation_total),
        ),
        **{f"next_{AHEAD[of]}_days": sorted(ahead, key=lambda x: x["date"])},
        lowest_cash_ahead=tidy(
            within_days=OUTLOOK_DAYS, around=r.outlook.lowest.day, about=number(r.outlook.lowest.median, 0),
            range_80_percent=[number(r.outlook.lowest.low, 0), number(r.outlook.lowest.high, 0)],
        ) if r.outlook else None,
        without_a_category=tidy(count=count, amount=number(value)) if count else None,
        statements_read_only_to={account: last for account, last in r.unread},
        notes=[
            *(["Of a loan's installment only the interest and taxes are spending; the rest pays back the debt."]
              if any(x.cost != x.amount for x in r.regular) else []),
            *(str(n) for n in r.notes),
        ],
    )


def upcoming_payments(ledger: Ledger, days: Annotated[int, Field(ge=1, le=120)] = 30) -> dict:
    """What is expected to be paid and received in the next days: bills, subscriptions, rent, salary, card and loan
    installments; what is late too. Money out is negative."""
    from financeproject.reports.recurring import upcoming

    rows = upcoming(ledger.session, ledger.today, days)
    totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for u in rows:
        totals["to_pay" if u.direction < 0 else "to_receive"][u.commodity] += u.amount
    return tidy(
        until=ledger.today + timedelta(days=days), payments=[_coming(u) for u in rows],
        **{k: {code: number(v) for code, v in by.items()} for k, by in totals.items()},
        notes=[
            *([] if rows else ["Nothing regular is expected in these days."]),
            "The rest of a card's bill (what is not in installments) is not here; see cash_forecast.",
        ],
    )


def regular_payments(ledger: Ledger) -> dict:
    """The payments and receipts that repeat, found in the ledger: subscriptions, bills, rent, salary. With what each comes to
    a month, when it is due next, and those that seem to have stopped."""
    from financeproject.core.recurring import ACTIVE, STOPPED
    from financeproject.reports.recurring import recurring

    kept, stopped = [], []
    monthly: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for x in recurring(ledger.session):
        status = x.status(ledger.today)
        if status == STOPPED:
            stopped.append(tidy(what=x.label, every=x.period.name, last=x.last.on))
            continue
        a_month = x.typical / x.period.months if x.period.months else x.typical * Decimal(365.25 / 12 / x.period.days)
        monthly["paid_a_month" if x.direction < 0 else "received_a_month"][x.commodity] += a_month
        raised = next((step for step in reversed(x.steps) if step.holds), None) if x.fixed else None
        kept.append(
            tidy(
                what=x.label, category=x.category, every=x.period.name, amount=number(x.direction * x.typical),
                currency=_currency(x.commodity), amount_varies=not x.fixed, a_month=number(x.direction * a_month),
                changed=tidy(on=x.occurrences[raised.at].on, was=number(x.amounts[raised.at - 1])) if raised else None,
                last=x.last.on, next=x.next_due,
                status=status if status != ACTIVE else None, times=len(x.occurrences),
            )
        )
    return tidy(
        **{k: {code: number(v) for code, v in by.items()} for k, by in monthly.items()},
        payments=sorted(kept, key=lambda row: row["a_month"]), seem_to_have_stopped=stopped,
        notes=[] if kept else ["No payment repeats regularly yet."],
    )


def unusual_payments(
    ledger: Ledger,
    days: Annotated[int, Field(ge=1, le=366, description="How many days back")] = 60,
    sensitivity: Annotated[Literal["low", "normal", "high"], Field(description="high finds more, with more false alarms")] = "normal",
) -> dict:
    """Payments that stand out against the household's own past: a changed subscription, a bill far from its usual amount,
    something charged twice, a large payment to somebody new. Each may well be fine; it is where to look first."""
    from financeproject.reports.anomalies import scan

    r = scan(ledger.session, ledger.today, days, sensitivity)
    return tidy(
        findings=[_finding(f) for f in r.findings], payments_looked_at=r.checked, compared_with_earlier_ones=r.compared,
        differences_left_out_under=number(r.matter, 0),
        notes=[
            *([] if r.findings else ["Nothing stands out."]),
            *(["The ledger goes back less than three months: little can be judged yet."] if "short" in r.notes else []),
        ],
    )


def cash_forecast(
    ledger: Ledger,
    days: Annotated[int, Field(ge=1, le=366)] = 60,
    floor: Annotated[float, Field(description="Also the chance of the cash going under this many lira")] = 0,
) -> dict:
    """The cash of the next days (accounts usable the same day), with the range it will probably stay in and the chance of
    running out. Simulated from the household's own past and its regular payments; not advice."""
    from financeproject.reports.forecast import LABELS, forecast

    f = forecast(ledger.session, ledger.today, days, thresholds=tuple(sorted({0.0, float(floor)})))
    low = f.lowest

    def at(k: int) -> dict:
        return tidy(
            day=f.dates[k], about=number(f.median[k], 0), range_80_percent=[number(f.paths[0.1][k], 0), number(f.paths[0.9][k], 0)],
        )

    marks = sorted({d for d in (7, 14, 30, 60, 90, 180, 270) if d < days} | {days})
    return tidy(
        cash_today=number(f.start, 0), ahead=[at(d - 1) for d in marks],
        lowest_on_the_way=tidy(around=low.day, about=number(low.median, 0), range_80_percent=[number(low.low, 0), number(low.high, 0)]),
        chance_of_going_under_percent={str(number(t, 0)): percent(chance) for t, chance in f.below.items()},
        expected_flows=[
            tidy(
                month=_month(m.month), first_day=m.first, last_day=m.last,
                **{LABELS[line].lower(): number(v, 0) for line, v in m.flows.items() if round(v)}, together=number(m.net, 0),
            )
            for m in f.months
        ],
        notes=[
            *(str(n) for n in f.notes),
            f"Prices are taken to rise {percent(f.inflation)} percent a year ({f.inflation_source}); drawn from the past {f.weeks} weeks.",
        ],
    )


# --------------------------------------------------------------------------- budgets, goals, what if


def _budget(line) -> dict:
    return tidy(
        category=line.path, budget=number(line.budget), carried_over=number(line.carried) if line.carried else None,
        spent=number(line.spent), still_expected=number(line.still_to_come) if line.still_to_come else None,
        left=number(line.left), status={"ok": "within", "tight": "will not be enough", "over": "over"}.get(line.status, line.status),
    )


def budgets(ledger: Ledger, month: Month = None) -> dict:
    """The monthly budgets: what is spent, what is still expected this month, and what is left. Default: this month."""
    from financeproject.reports.budgets import budget_report

    r = budget_report(ledger.session, _parse_month(month), ledger.today)
    if not r.lines:
        return {"notes": ["No budgets are set. The user can set them on the page Budgets, or with: finance budget set"]}
    return tidy(
        month=_month(r.month), days_left=r.days_left if r.current else None, budgets=[_budget(line) for line in r.lines],
        together=tidy(available=number(r.budgeted), spent=number(r.spent), left=number(r.left)),
        spent_without_a_budget=_most(dict(r.unbudgeted)), spent_without_a_budget_together=number(r.outside),
    )


def goals(ledger: Ledger) -> dict:
    """The savings goals: what is there for each, what each needs a month, and the chance of reaching it in time, by
    simulation. Amounts are in today's prices."""
    from financeproject.reports.goals import NOTES, SAVINGS, goal_report

    r = goal_report(ledger.session, ledger.today)
    if not r.lines:
        return {"notes": ["No goals are set. The user can set them on the page Goals, or with: finance goal set"]}
    return tidy(
        goals=[
            tidy(
                goal=line.goal.name, amount=number(line.amount, 0), by_the_end_of=_month(line.goal.due),
                counts="savings" if line.goal.counts == SAVINGS else "net worth", there_for_it=number(line.have, 0),
                there_percent=percent(line.share), needed_a_month=number(line.needed, 0), chance_percent=percent(line.chance, 0),
                half_the_futures_reach_it_by=_month(line.when) if line.when else None, status=line.status, note=line.goal.note,
            )
            for line in r.lines
        ],
        needed_a_month_for_all=number(r.steady, 0),
        grows_a_month={"savings" if k == SAVINGS else "net worth": number(v, 0) for k, v in r.growth.items()},
        notes=[r.error, *(str(n) for n in r.warnings), *(NOTES[c].format(months=r.months) for c in r.notes)] if r.error
        else [*(str(n) for n in r.warnings), *(NOTES[c].format(months=r.months) for c in r.notes)],
    )


class Change(BaseModel):
    """One thing that happens in a scenario."""

    model_config = ConfigDict(extra="forbid")

    what: Annotated[
        Literal[
            "income_stops", "income_changes", "spending_changes", "price_raised", "payment", "purchase", "loan", "inflation",
            "dollar", "gold", "policy_rate",
        ],
        Field(description=(
            "income_stops: for `months` months (0: for good). income_changes, spending_changes: by `percent` from then on. "
            "price_raised: the fixed payment `name` (rent, a subscription) by `percent`. payment: `amount` is spent once. "
            "purchase: the same, for something that keeps its value. loan: `amount` is borrowed, paid back in `months` "
            "installments at `rate_percent` a month. inflation: `percent` a year. dollar: the dollar and the euro cost "
            "`percent` more. gold: its dollar price changes by `percent`. policy_rate: it is `percent` a year from then on."
        )),
    ]
    month: Month = None
    percent: float | None = None
    amount: Annotated[float | None, Field(gt=0, description="Lira of today's prices")] = None
    months: Annotated[int | None, Field(ge=0, le=360)] = None
    rate_percent: Annotated[float | None, Field(ge=0)] = None
    name: Annotated[str | None, Field(description="A payment or an income, as regular_payments names it")] = None


_KINDS = {
    # what → the event of reports.scenario, and the fields it needs
    "income_stops": ("stop", ("months",)), "income_changes": ("income", ("percent",)), "spending_changes": ("spending", ("percent",)),
    "price_raised": ("raise", ("name", "percent")), "payment": ("payment", ("amount",)), "purchase": ("payment", ("amount",)),
    "loan": ("loan", ("amount", "months", "rate_percent")), "inflation": ("inflation", ("percent",)), "dollar": ("lira", ("percent",)),
    "gold": ("gold", ("percent",)), "policy_rate": ("rate", ("percent",)),
}


def _event(change: Change):
    from financeproject.reports.scenario import Event

    kind, needs = _KINDS[change.what]
    if missing := [name for name in needs if getattr(change, name) is None]:
        raise FinanceError(f"{change.what} needs {' and '.join(missing)}.")
    value = change.amount if "amount" in needs else (change.percent or 0.0) / 100
    label = change.name or ("" if kind not in ("payment", "loan") else change.what)
    return Event(
        kind, _parse_month(change.month), value, count=change.months or 0, rate=(change.rate_percent or 0.0) / 100, label=label,
        keep=change.what == "purchase",
    )


def what_if(
    ledger: Ledger,
    changes: Annotated[list[Change], Field(max_length=12, description="What happens; empty: nothing special")] = (),
    months: Annotated[int, Field(ge=1, le=60, description="How far ahead")] = 24,
) -> dict:
    """The household's cash and net worth month by month if something happens: a job lost, a rent raised, a car bought, a
    loan taken, a jump of the dollar; next to the same futures without it. Simulated from the past of the markets and of the
    household, in today's prices; not advice. Takes a few seconds."""
    from financeproject.reports.scenario import scenario

    r = scenario(ledger.session, ledger.today, months, [_event(c) for c in changes])
    o, base = r.outcome, r.baseline
    marks = sorted({k for k in range(3 if months <= 24 else 6, months + 1, 3 if months <= 24 else 6)} | {months})

    def at(m) -> dict:
        return tidy(
            cash=number(m.cash[0.5], 0), cash_range_80_percent=[number(m.cash[0.1], 0), number(m.cash[0.9], 0)],
            net_worth=number(m.worth[0.5], 0), net_worth_range_80_percent=[number(m.worth[0.1], 0), number(m.worth[0.9], 0)],
        )

    return tidy(
        prices_of=ledger.today, cash_today=number(o.start_cash, 0), net_worth_today=number(o.start_worth, 0),
        by_month=[
            {
                "at_the_end_of": _month(o.months[k].month),
                **(at(o.months[k]) if base is None else {"with_it": at(o.months[k]), "without_it": at(base.months[k])}),
            }
            for k in marks
        ],
        chance_that_cash_runs_out_percent=percent(o.below) if base is None
        else {"with_it": percent(o.below), "without_it": percent(base.below)},
        cash_first_below_zero_in_half_the_futures_at_the_end_of=next((_month(m.month) for m in o.months if m.cash[0.5] < 0), None),
        lowest_cash_on_the_way=number(o.lowest[0.5], 0) if base is None
        else {"with_it": number(o.lowest[0.5], 0), "without_it": number(base.lowest[0.5], 0)},
        notes=[str(n) for n in r.notes],
    )


# --------------------------------------------------------------------------- inflation, debts, investments


def inflation(ledger: Ledger, month: Month = None) -> dict:
    """The household's own inflation over twelve months, as its own spending weighs the prices of the CPI's groups, next to the
    official CPI; and the groups that make the difference."""
    from financeproject.core.coicop import SHORT_NAMES
    from financeproject.reports.basket import NOTES, note_fields, personal_inflation

    r = personal_inflation(ledger.session, _parse_month(month), ledger.today)
    return tidy(
        month=_month(r.month), yours_percent=percent(r.change), cpi_percent=percent(r.cpi_change),
        difference_points=percent(r.change - r.cpi_change),
        groups=[
            tidy(
                group=SHORT_NAMES[g.group], price_change_percent=percent(g.change), your_weight_percent=percent(g.yours),
                cpi_weight_percent=percent(g.cpi), your_part_points=percent(g.yours_part), cpi_part_points=percent(g.cpi_part),
            )
            for g in r.rows
        ],
        earlier={_month(m): {"yours_percent": percent(r.yours[m]), "cpi_percent": percent(r.cpi[m])} for m in r.months[-12:-1]},
        notes=[NOTES[code].format(**note_fields(args, _share)) for code, args in r.notes],
    )


def debts(ledger: Ledger) -> dict:
    """What is owed: the cards, with the installments billed in later months, and the loans, with what is still to pay, what
    they cost a year after inflation, and when they end."""
    from financeproject.reports.debt import debt_report

    r = debt_report(ledger.session, ledger.today)
    rows = []
    for d in r.lines:
        state, following = d.state, d.state.next if d.state else None
        rows.append(
            tidy(
                account=d.account, kind=KINDS[d.kind].label if d.kind in KINDS else d.kind, owed=number(d.owed),
                currency=_currency(d.commodity), of_it_installments_of_later_months=number(d.later_installments) if d.later_installments else None,
                installments_left=len(state.remaining) if state else None, still_to_pay=number(state.still_to_pay) if state else None,
                next_installment=tidy(date=following.due, amount=number(following.payment)) if following else None,
                ends=state.last_due if state else None, cost_a_year_percent=percent(d.effective_rate),
                cost_with_fees_a_year_percent=percent(d.cost_rate), cost_after_inflation_percent=percent(d.real_rate),
                still_to_pay_in_todays_money=number(d.today_value),
            )
        )
    return tidy(
        owed_together=number(r.owed), debts=rows,
        inflation_used_percent=percent(r.inflation.rate) if r.inflation and any(d.state for d in r.lines) else None,
        notes=[] if rows else ["Nothing is owed."],
    )


def investments(
    ledger: Ledger,
    first_day: Annotated[date | None, Field(description="Default: the portfolio's first day")] = None,
    last_day: date | None = None,
) -> dict:
    """The funds, shares, gold and foreign currency: what was put in and what became of it, in lira, in constant prices, in
    dollars and in gold; next to lira kept at the policy rate; how much it swings; and what is too much in one place."""
    from financeproject.reports.investments import (
        DEFAULT_KINDS,
        concentration_report,
        returns_report,
        risk_report,
    )

    s, end = ledger.session, min(last_day or ledger.today, ledger.today)
    if s.scalar(select(Account.id).where(Account.type == ASSET, Account.kind.in_(DEFAULT_KINDS)).limit(1)) is None:
        raise FinanceError("The ledger has no investment accounts (funds, shares, gold or foreign currency).")
    market = load_market_data(s)
    r = returns_report(s, first_day, end, market=market)
    risk = risk_report(s, first_day, end, market=market)
    shares = concentration_report(s, ledger.today, market=market)

    def returns(x) -> dict:
        return tidy(
            value_at_the_start=number(x.start_value) if x.start_value else None, put_in=number(x.inflows), taken_out=number(x.outflows),
            value_at_the_end=number(x.end_value), gain=number(x.gain), return_percent=percent(x.twr), return_a_year_percent=percent(x.twr_year),
            return_a_year_on_the_money_put_in_percent=percent(x.money_weighted),
        )

    fall = risk.drawdown
    return tidy(
        first_day=r.start, last_day=r.end, accounts=list(r.accounts), in_units={x.name: returns(x) for x in r.units},
        in_lira_by_account={x.name: returns(x) for x in r.by_account},
        lira_at_the_policy_rate=tidy(return_percent=percent(r.cash.total), return_a_year_percent=percent(r.cash.year)) if r.cash else None,
        swings=tidy(
            volatility_a_year_percent=percent(risk.volatility),
            largest_fall=tidy(percent=percent(fall.depth), from_day=fall.peak, to_day=fall.bottom, recovered=fall.recovered) if fall else None,
        ),
        financial_assets_shares_percent=tidy(
            holdings={x.name: percent(x.share) for x in shares.by_holding[:DETAILS]},
            institutions={x.name: percent(x.share) for x in shares.by_institution[:DETAILS]},
            currencies={x.name: percent(x.share) for x in shares.by_currency[:DETAILS]},
        ),
        too_much_in_one_place=shares.flags(),
        notes=["The CPI is not published to the last day; prices are held constant since."] if r.cpi_extrapolated else [],
    )


TOOLS = {
    # tool → the title a person sees
    overview: "Overview", accounts: "Accounts and balances", categories: "Categories", transactions: "Search transactions",
    income_and_spending: "Income and spending", net_worth: "Net worth", what_changed: "What changed", summary: "Week or month in short",
    upcoming_payments: "Upcoming payments", regular_payments: "Regular payments", unusual_payments: "Unusual payments",
    cash_forecast: "Cash forecast", what_if: "What if", budgets: "Budgets", goals: "Goals", inflation: "Your inflation",
    debts: "Debts", investments: "Investments",
}
"""The tools that read the ledger, in the order they are listed."""
