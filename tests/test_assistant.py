"""The ledger for an AI assistant: what the tools answer, that they cannot change anything, and the server itself."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shlex
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pydantic_core
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from financeproject import config
from financeproject.assistant import connect, statements, tools
from financeproject.assistant.statements import Line, draft_statement, drafts, refusal
from financeproject.assistant.tools import (
    TOOLS,
    Change,
    Ledger,
    accounts,
    budgets,
    categories,
    debts,
    goals,
    income_and_spending,
    investments,
    net_worth,
    number,
    overview,
    regular_payments,
    summary,
    tidy,
    transactions,
    upcoming_payments,
    what_changed,
    what_if,
)
from financeproject.cli import app
from financeproject.demo import create_demo_ledger
from financeproject.errors import FinanceError
from financeproject.ingest import drafts as waiting_room
from financeproject.ingest.drafts import DraftError
from financeproject.ledger.accounts import close_account, create_account
from financeproject.ledger.db import (
    create_ledger,
    make_engine,
    read_only,
    session_scope,
)
from financeproject.ledger.models import Account, Base, Transaction
from financeproject.ledger.queries import find_transactions, movements
from financeproject.ledger.transactions import (
    Leg,
    add_transaction,
    opening_balance,
    record_exchange,
    record_expense,
    record_income,
    record_transfer,
)
from financeproject.prices.store import upsert_price
from financeproject.reports.balance_sheet import build_balance_sheet
from financeproject.reports.scenario import scenario

D = Decimal
BANK, CARD, DOLLARS = "Assets:Bank:Checking", "Liabilities:Credit Card:Blue", "Assets:FX:Dollars"
GROCERIES, BISTRO = "Expenses:Food:Groceries", "Expenses:Food:Restaurants"
TODAY = date(2026, 10, 14)  # a Wednesday
DEMO_DAY = date(2026, 12, 20)


# --------------------------------------------------------------------------- a small household, worked out by hand


def household(s) -> None:
    """A salary of 40,000 on the 1st, a rent of 15,000 on the 3rd, 1,000 of groceries on the card every Wednesday, a
    subscription raised in June, a bistro twice, the card paid on the 10th, and 1,000 dollars bought."""
    create_account(s, BANK, kind="checking", commodity="TRY", owner="Deniz", institution="Sample Bank")
    create_account(s, DOLLARS, kind="fx", commodity="USD", owner="Ada")
    create_account(s, CARD, kind="credit_card", commodity="TRY")
    create_account(s, "Assets:Bank:Old", kind="checking", commodity="TRY")
    for path in (GROCERIES, BISTRO, "Expenses:Rent", "Expenses:Subscriptions", "Income:Salary", "Income:Other", "Expenses:Other"):
        create_account(s, path)
    close_account(s, "Assets:Bank:Old", date(2026, 2, 1))
    for on, usd in ((date(2026, 1, 1), 40), (date(2026, 10, 12), 48)):
        upsert_price(s, "USD", "TRY", on, D(usd), "test")
    opening_balance(s, BANK, D(100000), date(2026, 1, 1))
    for m in range(1, 11):
        record_income(s, D(40000), "Income:Salary", BANK, date(2026, m, 1), "SALARY", "EMPLOYER")
        record_expense(s, D(15000), "Expenses:Rent", BANK, date(2026, m, 3), "RENT", "LANDLORD")
        record_expense(s, D(100 if m < 6 else 130), "Expenses:Subscriptions", BANK, date(2026, m, 7), "FILMS", "FILMS")
        if m > 1:
            record_transfer(s, D(4000), BANK, CARD, date(2026, m, 10), "Card payment")
    on = date(2026, 1, 7)
    while on <= TODAY:
        record_expense(s, D(1000), GROCERIES, CARD, on, "POS MARKET 12", "MARKET")
        on += timedelta(days=7)
    record_expense(s, D("450.50"), BISTRO, CARD, date(2026, 9, 12), "Kağıthane bistro", "BİSTRO")
    record_expense(s, D("600"), BISTRO, BANK, date(2026, 10, 10), "Bistro", "BİSTRO")
    record_exchange(s, BANK, D(40000), DOLLARS, D(1000), date(2026, 3, 2))


@pytest.fixture(scope="module")
def books(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("assistant") / "ledger.sqlite"
    create_ledger(path)
    engine = make_engine(path)
    with session_scope(engine) as s:
        household(s)
    engine.dispose()
    return path


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("assistant-demo") / "demo.sqlite"
    create_demo_ledger(path, date(2025, 12, 1), DEMO_DAY, synthetic=True)
    return path


def ask(path: Path, tool, today: date = TODAY, **arguments) -> dict:
    """The answer as the assistant reads it: through JSON."""
    with read_only(path) as s:
        return json.loads(pydantic_core.to_json(tool(Ledger(s, path, today), **arguments)))


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- reading only


def test_the_ledger_cannot_be_changed_through_a_tool(books):
    before = fingerprint(books)
    with read_only(books) as s, pytest.raises(OperationalError, match="readonly"):
        s.execute(text("DELETE FROM transactions"))
    with read_only(books) as s:
        s.add(Account(path="Expenses:New", type="expense"))
        with pytest.raises(OperationalError, match="readonly"):
            s.flush()
        s.rollback()
        assert s.scalar(text("SELECT fold('ŞEKER')")) == "seker"  # searches work as everywhere
    assert fingerprint(books) == before and not list(books.parent.glob("*-journal"))


def test_what_is_no_ledger_is_refused_and_not_made(books, tmp_path):
    missing = tmp_path / "none" / "ledger.sqlite"
    with pytest.raises(FinanceError, match="No ledger at"), read_only(missing):
        pass
    assert not missing.parent.exists()
    (tmp_path / "empty.sqlite").touch()
    with pytest.raises(FinanceError, match="is not a financeproject ledger"), read_only(tmp_path / "empty.sqlite"):
        pass
    old = tmp_path / "with space & ü.sqlite"
    old.write_bytes(books.read_bytes())
    engine = make_engine(old)
    with session_scope(engine) as s:
        s.execute(text("DROP TABLE goals"))
    with pytest.raises(FinanceError, match="older version"), read_only(old):
        pass
    Base.metadata.create_all(engine)
    engine.dispose()
    with read_only(old) as s:
        assert s.scalar(select(Transaction.id).limit(1))


def test_every_tool_answers_from_the_demo_household(demo):
    before = fingerprint(demo)
    needed = {what_changed: {"first_day": date(2026, 11, 1), "last_day": date(2026, 11, 30)}}
    for tool in TOOLS:
        with read_only(demo) as s:
            answer = tool(Ledger(s, demo, DEMO_DAY), **needed.get(tool, {}))
        shown = pydantic_core.to_json(answer).decode()  # what is no number would be written as NaN
        assert answer and "NaN" not in shown and "Infinity" not in shown, tool.__name__
        assert len(shown) < 20_000, (tool.__name__, len(shown))  # an answer has to be read, and paid for
        assert None not in answer.values() and [] not in answer.values(), tool.__name__
    assert fingerprint(demo) == before


# --------------------------------------------------------------------------- the figures


def test_figures_are_rounded_and_nothing_is_left_empty():
    assert (number(D("1.005")), number(-0.001), number(1234.6, 0), number(math.nan), number(None)) == (1.0, 0.0, 1235, None, None)
    assert str(number(-0.001)) == "0.0" and isinstance(number(D(5), 0), int)
    assert tidy(a=0, b=None, c="", d=[], e=False, f=0.0, g=True, h={}) == {"a": 0, "f": 0.0, "g": True}


def test_overview(books):
    r = ask(books, overview)
    with read_only(books) as s:
        sheet = build_balance_sheet(s, TODAY)
    bank = 100000 + 10 * 40000 - 10 * 15000 - (5 * 100 + 5 * 130) - 9 * 4000 - 600 - 40000
    card = 41 * 1000 + 450.50 - 9 * 4000
    assert r["net_worth"]["assets"] == bank + 48000 == float(sheet.net_worth.assets)
    assert r["net_worth"]["debts"] == card and r["net_worth"]["lira"] == bank + 48000 - card
    assert r["net_worth"]["usd"] == round((bank + 48000 - card) / 48, 2) and "gold_grams" not in r["net_worth"]
    assert r["ledger"] == {"first_entry": "2026-01-01", "last_entry": "2026-10-14", "people": ["Ada", "Deniz"]}
    assert r["months"] == [
        {"month": "2026-09", "income": 40000.0, "spending": 15000 + 130 + 5 * 1000 + 450.5, "saved": 19419.5, "savings_rate_percent": 48.5},
        {"month": "2026-10", "so_far_to": "2026-10-14", "income": 40000.0, "spending": 17730.0, "saved": 22270.0, "savings_rate_percent": 55.7},
    ]
    assert "needs_attention" not in r


def test_the_demo_household_is_named_as_made_up(demo, monkeypatch):
    monkeypatch.setattr(config, "demo_db_path", lambda: demo)
    assert "nobody's real money" in ask(demo, overview, DEMO_DAY)["ledger"]["made_up"]


def test_accounts_and_categories(books):
    r = ask(books, accounts)
    assert [a["account"] for a in r["assets"]] == [BANK, DOLLARS]
    assert r["assets"][1] == {
        "account": DOLLARS, "kind": "Foreign currency (account or cash)", "owner": "Ada", "currency": "USD", "balance": 1000.0, "in_lira": 48000.0,
    }
    assert r["debts"] == [{"account": CARD, "kind": "Credit card", "owner": "shared", "currency": "TRY", "balance": 5450.5}]
    old = ask(books, accounts, closed=True)["assets"]
    assert {"account": "Assets:Bank:Old", "closed_on": "2026-02-01"}.items() <= next(a for a in old if a["account"].endswith("Old")).items()
    assert ask(books, categories)["spending"] == [
        BISTRO.replace("Restaurants", "Groceries"), BISTRO, "Expenses:Other", "Expenses:Rent", "Expenses:Subscriptions", "Expenses:Uncategorized",
    ]


def test_the_totals_of_a_search_are_of_everything_found(books):
    r = ask(books, transactions, category="food", limit=2)
    assert (r["found"], r["shown"], len(r["transactions"])) == (43, 2, 2)
    assert r["total"] == {"spent": {"TRY": 41 * 1000 + 450.5 + 600}} and r["categories"] == [GROCERIES, BISTRO]
    assert r["transactions"][0] == {
        "id": r["transactions"][0]["id"], "date": "2026-10-14", "payee": "MARKET", "description": "POS MARKET 12", "amount": -1000.0,
        "account": CARD, "category": GROCERIES,
    }
    # a category and an account together: the bistro paid by the bank, found by letters without their marks too
    r = ask(books, transactions, category="Restaurants", account="Checking")
    assert r["found"] == 1 and r["total"] == {"spent": {"TRY": 600.0}} and r["categories"] == BISTRO
    assert ask(books, transactions, text="kagithane")["transactions"][0]["payee"] == "BİSTRO"
    # an account: what left it and what came; a transfer between two accounts is neither for the household
    r = ask(books, transactions, account=BANK, first_day=date(2026, 9, 1), last_day=date(2026, 9, 30))
    assert r["found"] == 4 and r["total"] == {"TRY": {"out": 15000.0 + 130 + 4000, "into": 40000.0}}
    r = ask(books, transactions, text="card payment")
    assert r["found"] == 9 and "total" not in r
    assert r["transactions"][0]["accounts"] == [{"name": BANK, "amount": -4000.0}, {"name": CARD, "amount": 4000.0}]
    r = ask(books, transactions, category="Salary")
    assert r["total"] == {"received": {"TRY": 400000.0}} and r["transactions"][0]["amount"] == 40000.0
    # dollars are named, and the largest come first when asked
    r = ask(books, transactions, account="Dollars")
    assert r["total"] == {"USD": {"into": 1000.0}} and {"name": DOLLARS, "amount": 1000.0, "currency": "USD"} in r["transactions"][0]["accounts"]
    largest = ask(books, transactions, order="largest", category="Food", limit=3, offset=0)["transactions"]
    assert [t["amount"] for t in largest] == [-1000.0] * 3
    assert ask(books, transactions, order="largest", limit=1)["transactions"][0]["account"] == BANK  # the opening balance
    assert ask(books, transactions, uncategorized=True) == {"found": 0, "shown": 0, "transactions": []}


def test_a_name_that_means_nothing_or_too_much_is_an_error(books):
    with pytest.raises(FinanceError, match="There is no 'travel'. The tool categories"):
        ask(books, transactions, category="travel")
    with pytest.raises(FinanceError, match="more than one: .*Expenses:Other, Income:Other"):
        ask(books, transactions, category="Other")
    with pytest.raises(FinanceError, match="'ban' can mean more than one: Assets:Bank:Checking, Assets:Bank:Old"):
        ask(books, transactions, account="ban")
    with pytest.raises(FinanceError, match="There is no ':'"):
        ask(books, transactions, category=":")


def test_a_split_transaction_shows_its_parts(session):
    create_account(session, BANK, kind="checking", commodity="TRY")
    for path in (GROCERIES, "Expenses:Home"):
        create_account(session, path)
    legs = [Leg(BANK, D(-300)), Leg(GROCERIES, D(220)), Leg("Expenses:Home", D(80))]
    tx = add_transaction(session, TODAY, "Market", legs, note="with a lamp")
    session.flush()
    assert tools._transaction(tx) == {
        "id": tx.id, "date": TODAY, "description": "Market", "amount": -300.0, "account": BANK,
        "categories": [{"name": GROCERIES, "amount": -220.0}, {"name": "Expenses:Home", "amount": -80.0}], "note": "with a lamp",
    }


def test_movements_are_net_for_each_transaction(session):
    create_account(session, BANK, kind="checking", commodity="TRY")
    create_account(session, CARD, kind="credit_card", commodity="TRY")
    create_account(session, GROCERIES)
    record_expense(session, D(100), GROCERIES, CARD, date(2026, 5, 1), "a")
    add_transaction(session, date(2026, 5, 2), "refund", [Leg(CARD, D(30)), Leg(GROCERIES, D(-30))])
    record_transfer(session, D(70), BANK, CARD, date(2026, 5, 3), "card payment")
    session.flush()
    assert movements(session) == {"TRY": (D(100), D(30))}
    assert movements(session, start=date(2026, 5, 2)) == {"TRY": (D(0), D(30))}
    ids = [session.scalar(select(Account.id).where(Account.path == path)) for path in (CARD, GROCERIES)]
    assert movements(session, ids[:1]) == {"TRY": (D(100), D(100))} and movements(session, ids[1:]) == {"TRY": (D(30), D(100))}
    assert movements(session, text="nothing") == {}
    assert find_transactions(session, among=[ids[:1], ids[1:]])[1] == 2


def test_income_and_spending_by_month(books):
    r = ask(books, income_and_spending, first_month="2026-08", last_month="2026-10")
    assert [m["month"] for m in r["months"]] == ["2026-08", "2026-09", "2026-10"]
    food = next(row for row in r["spending"] if row["category"] == "Expenses:Food")
    assert food["by_month"] == {"2026-08": 4000.0, "2026-09": 5450.5, "2026-10": 2600.0} and food["total"] == 12050.5
    assert food["average_a_month"] == round((4000 + 5450.5) / 2, 2)  # October is not over
    assert r["notes"] == ["2026-10 is not over; the averages leave it out."]
    assert r["together"]["saved"] == round(sum(m["saved"] for m in r["months"]), 2) == round(r["together"]["income"] - r["together"]["spending"], 2)
    deeper = ask(books, income_and_spending, first_month="2026-09", last_month="2026-09", detail=3)
    assert {row["category"] for row in deeper["spending"]} == {GROCERIES, BISTRO, "Expenses:Rent", "Expenses:Subscriptions"}
    assert deeper["spending"][0]["average_a_month"] == deeper["spending"][0]["total"] and "notes" not in deeper
    # in today's prices the earlier months weigh more
    real = ask(books, income_and_spending, first_month="2026-01", last_month="2026-02", prices="of_today")
    paid = ask(books, income_and_spending, first_month="2026-01", last_month="2026-02")
    assert real["together"]["spending"] > paid["together"]["spending"] and real["prices"].startswith("lira of 20")
    # before the ledger there is nothing, and a very long past is asked for in parts
    assert ask(books, income_and_spending, first_month="2020-01", last_month="2026-01")["months"] == paid["months"][:1]
    with pytest.raises(FinanceError, match="no months to show"):
        ask(books, income_and_spending, first_month="2019-01", last_month="2019-12")
    with pytest.raises(FinanceError, match="at most 36 months"):
        ask(books, income_and_spending, date(2030, 1, 1), first_month="2026-01")


def test_why_the_net_worth_and_the_cash_changed(books):
    r = ask(books, what_changed, first_day=date(2026, 9, 1), last_day=date(2026, 10, 14))
    parts = r["flows"]
    assert parts["income"]["total"] == 80000.0
    assert parts["spending"]["of_it"] == {
        "Expenses:Rent": -30000.0, "Expenses:Food": -8050.5, "Expenses:Subscriptions": -260.0,
    }
    assert r["prices_and_exchange_rates"] == {"total": 8000.0, "of_it": {"USD": 8000.0}}
    whole = sum(p["total"] for p in parts.values()) + r["prices_and_exchange_rates"]["total"]
    assert whole == pytest.approx(r["change"], abs=0.01) and r["change"] == pytest.approx(r["at_the_end"] - r["at_the_start"], abs=0.01)
    r = ask(books, what_changed, first_day=date(2026, 9, 1), last_day=date(2026, 9, 30), of="cash")
    assert r["flows"]["card payments"]["total"] == -4000.0 and r["flows"]["spending"]["total"] == -15130.0  # the card's is not cash yet
    # many categories: the largest by name, the others together
    parts = {f"c{k}": D(k) for k in range(1, 12)}
    named = tools._most(parts, 3)
    assert named == {"c11": 11.0, "c10": 10.0, "c9": 9.0, "8 others": 36.0}


def test_net_worth_month_by_month(books):
    r = ask(books, net_worth, months=3)
    assert [row["day"] for row in r["by_month"]] == ["2026-07-31", "2026-08-31", "2026-09-30", "2026-10-14"]
    assert r["today"]["assets"] == {"Checking account (demand deposit)": 272250.0, "Foreign currency (account or cash)": 48000.0}
    assert r["today"]["by_owner"] == {"Deniz": 272250.0, "Ada": 48000.0, "shared": -5450.5}
    assert r["by_month"][-1]["lira"] == round(ask(books, overview)["net_worth"]["lira"])


def test_a_month_in_short(books):
    r = ask(books, summary, of="month", day=date(2026, 9, 15))
    c = r["compared_with_an_average_month"]
    assert r["month"] == "2026-09-01 to 2026-09-30" and r["spending"] == 20580.5 and c["earlier_ones_compared"] == 7
    assert c["made_the_difference"][0]["category"] in (GROCERIES, BISTRO, "Expenses:Rent")
    assert {p["payee"] for p in r["regular_payments"]} == {"LANDLORD", "FILMS"}
    assert r["net_worth"]["change"] == r["saved"] == 19419.5 and "budgets" not in r
    week = ask(books, summary)
    assert week["week"] == "2026-10-05 to 2026-10-11" and "so_far_to" not in week
    assert [(p["date"], p["what"], p["amount"]) for p in week["next_7_days"]] == [("2026-10-14", "MARKET", -1000.0)]
    # paying the card empties the account without being spending: the answer says where the money went
    assert week["cash"]["change"] == -4730.0 and week["cash"]["of_it"] == {"spending": -730.0, "card payments": -4000.0}
    now = ask(books, summary, day=TODAY)
    assert now["so_far_to"] == "2026-10-14" and now["spending"] == 1000.0 and "next_7_days" not in now


def test_regular_and_upcoming_payments(books):
    r = ask(books, regular_payments)
    films = next(p for p in r["payments"] if p["what"] == "FILMS")
    assert films["amount"] == -130.0 == films["a_month"] and films["changed"] == {"on": "2026-06-07", "was": 100.0}
    assert films["next"] == "2026-11-07" and "amount_varies" not in films and r["received_a_month"] == {"TRY": 40000.0}
    assert r["paid_a_month"]["TRY"] == pytest.approx(15130 + 1000 * 365.25 / 12 / 7, abs=0.01)
    r = ask(books, upcoming_payments, days=20)
    assert r["to_receive"] == {"TRY": 40000.0} and r["to_pay"] == {"TRY": 15000.0 + 2 * 1000}
    assert [p["date"] for p in r["payments"]] == sorted(p["date"] for p in r["payments"]) and r["until"] == "2026-11-03"


def test_an_empty_ledger_says_so(tmp_path):
    path = tmp_path / "new.sqlite"
    create_ledger(path)
    said = {}
    for tool in (*TOOLS, drafts):
        days = {"first_day": TODAY, "last_day": TODAY} if tool is what_changed else {}
        try:
            said[tool] = json.dumps(ask(path, tool, **days))
        except FinanceError as exc:
            said[tool] = str(exc)
    assert "no accounts yet" in said[overview] and "No payment repeats" in said[regular_payments]
    assert "Nothing stands out" in said[tools.unusual_payments] and "Nothing regular is expected" in said[upcoming_payments]
    assert all("no transactions" in said[tool] for tool in (income_and_spending, net_worth, summary, tools.cash_forecast, what_if))
    assert "no investment accounts" in said[investments] and "Nothing is owed" in said[debts] and "No draft" in said[drafts]


def test_what_is_not_set_says_so(books):
    assert "finance budget set" in ask(books, budgets)["notes"][0] and "finance goal set" in ask(books, goals)["notes"][0]
    d = ask(books, debts)
    assert d["owed_together"] == 5450.5 and d["debts"][0]["account"] == CARD and "inflation_used_percent" not in d


def test_budgets_goals_and_debts_of_the_demo(demo):
    b = ask(demo, budgets, DEMO_DAY)
    assert b["month"] == "2026-12" and b["days_left"] == 12 and {"category", "budget", "spent", "left", "status"} <= set(b["budgets"][0])
    assert b["together"]["left"] == pytest.approx(b["together"]["available"] - b["together"]["spent"], abs=0.01)
    g = ask(demo, goals, DEMO_DAY)["goals"]
    assert all(0 <= x["chance_percent"] <= 100 and x["counts"] in ("savings", "net worth") for x in g)
    loan = next(x for x in ask(demo, debts, DEMO_DAY)["debts"] if "installments_left" in x)
    assert loan["still_to_pay"] > loan["owed"] and loan["next_installment"]["date"] > "2026-12"


def test_what_of_a_loan_installment_is_spending(demo):
    r = ask(demo, summary, DEMO_DAY, day=DEMO_DAY)
    (loan,) = [p for p in r["regular_payments"] if "counted_as_spending" in p]
    assert 0 < loan["counted_as_spending"] < loan["amount"] and "pays back the debt" in r["notes"][0]
    assert sum(p.get("counted_as_spending", p["amount"]) for p in r["regular_payments"]) == pytest.approx(r["regular_payments_total"], abs=0.01)
    assert r["cash"]["change"] == pytest.approx(sum(r["cash"]["of_it"].values()), abs=0.02)


def test_the_share_that_was_saved_is_handed_over_for_a_month(demo):
    month = ask(demo, summary, DEMO_DAY, of="month")
    assert month["savings_rate_percent"] == round(100 * month["saved"] / month["income"], 1)
    # the salary comes once a month: a week's share would say nothing
    assert "savings_rate_percent" not in ask(demo, summary, DEMO_DAY, day=DEMO_DAY)


def test_a_scenario_is_the_report_s(demo):
    changes = [
        Change(what="income_stops", months=6, month="2027-03"), Change(what="payment", amount=50000, month="2027-02"),
        Change(what="loan", amount=100000, months=12, rate_percent=3), Change(what="inflation", percent=40),
        Change(what="dollar", percent=20), Change(what="purchase", amount=10000), Change(what="spending_changes", percent=-10),
    ]
    events = [tools._event(c) for c in changes]
    assert [(e.kind, e.value, e.count, round(e.rate, 4), e.keep) for e in events] == [
        ("stop", 0.0, 6, 0.0, False), ("payment", 50000, 0, 0.0, False), ("loan", 100000, 12, 0.03, False), ("inflation", 0.4, 0, 0.0, False),
        ("lira", 0.2, 0, 0.0, False), ("payment", 10000, 0, 0.0, True), ("spending", -0.1, 0, 0.0, False),
    ]
    r = ask(demo, what_if, DEMO_DAY, months=12, changes=changes)
    with read_only(demo) as s:
        report = scenario(s, DEMO_DAY, 12, events)
    assert [m["at_the_end_of"] for m in r["by_month"]] == ["2027-03", "2027-06", "2027-09", "2027-12"]
    assert r["by_month"][-1]["with_it"]["cash"] == round(report.outcome.months[12].cash[0.5])
    assert r["by_month"][-1]["without_it"]["net_worth"] == round(report.baseline.end_worth[0.5])
    assert r["lowest_cash_on_the_way"]["with_it"] < r["lowest_cash_on_the_way"]["without_it"]
    # with four months between two figures, the answer says itself when the cash is gone
    gone = "cash_first_below_zero_in_half_the_futures_at_the_end_of"
    first = next((f"{m.month:%Y-%m}" for m in report.outcome.months if m.cash[0.5] < 0), None)
    assert r.get(gone) == first
    broke = ask(demo, what_if, DEMO_DAY, months=9, changes=[Change(what="payment", amount=5e6, month="2027-05")])
    assert broke[gone] == "2027-05" and broke["chance_that_cash_runs_out_percent"]["with_it"] == 100.0
    alone = ask(demo, what_if, DEMO_DAY, months=1)
    assert "cash" in alone["by_month"][0] and isinstance(alone["chance_that_cash_runs_out_percent"], float)
    with pytest.raises(FinanceError, match="loan needs months and rate_percent"):
        ask(demo, what_if, DEMO_DAY, changes=[Change(what="loan", amount=5)])
    # a wrong name is an error, with the right ones
    with pytest.raises(FinanceError, match="no regular income 'Nobody'. The regular incomes: .*SAMPLE EMPLOYER"):
        ask(demo, what_if, DEMO_DAY, changes=[Change(what="income_stops", months=0, name="Nobody")])
    with pytest.raises(FinanceError, match="Those that stay the same: .*INTERNET PROVIDER"):
        ask(demo, what_if, DEMO_DAY, changes=[Change(what="price_raised", percent=10, name="Nothing")])


# --------------------------------------------------------------------------- handing in a statement


ROWS = [
    ("2026-10-01", "SALARY OCTOBER", 40000, 45000), ("2026-10-03", "RENT", -15000, 30000),
    ("2026-10-05", "SAMPLE MARKET 12", -1250.4, 28749.6), ("2026-10-09", "BISTRO", -749.6, 28000),
]


def printed(rows=ROWS) -> list[Line]:
    return [Line(date=d, description=what, amount=amount, balance=balance) for d, what, amount, balance in rows]


def text_pdf(path: Path, rows) -> Path:
    """A PDF of one page with these rows of text."""
    shown = " ".join(f"({row}) Tj T*" for row in rows)
    stream = f"BT /F1 10 Tf 14 TL 40 800 Td {shown} ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, places = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places)
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start
    path.write_bytes(out)
    return path


def pdf_text(rows=ROWS) -> list[str]:
    return [f"{d[8:]}.{d[5:7]}.{d[:4]}   {what}   {amount:,.2f}   {balance:,.2f}" for d, what, amount, balance in rows]


def test_a_statement_becomes_a_draft_and_not_a_transaction(books, tmp_path):
    before = fingerprint(books)
    pdf = text_pdf(tmp_path / "october.pdf", ["SAMPLE BANK", "BROUGHT FORWARD 5,000.00", *pdf_text()])
    r = ask(books, draft_statement, account="Checking", file_name="october.pdf", lines=printed(), opening_balance=5000,
            pdf_path=str(pdf), currency="TRY", reader="some-client 1.2")
    assert (r["draft"], r["lines"], r["first_day"], r["last_day"], r["state"]) == (1, 4, "2026-10-01", "2026-10-09", "adds up")
    assert {c["level"] for c in r["checks"]} <= {"good", "note"}
    assert "read_again" not in r and "finance draft import 1" in r["next"] and "replaced_draft" not in r
    kept = waiting_room.get(books, 1)
    assert kept.reader == "some-client 1.2" and kept.lines[2].amount == D("-1250.4") and kept.pdf is not None
    assert fingerprint(books) == before  # nothing in the ledger
    # the same statement read again takes its place, with a new number; another one does not
    again = ask(books, draft_statement, account=BANK, file_name="october.pdf", lines=printed()[::-1])
    assert (again["draft"], again["replaced_draft"]) == (2, 1) and [d.id for d in waiting_room.waiting(books)] == [2]
    assert waiting_room.get(books, 2).reader is None and "finance draft import 2" in again["next"]
    other = ask(books, draft_statement, account=BANK, file_name="receipt.jpg", lines=printed(ROWS[2:3]))
    assert other["draft"] == 3 and other["state"] == "the user should look at some places"
    listed = ask(books, drafts)["drafts"]
    assert [(d["draft"], d["file"], d["lines"]) for d in listed] == [(2, "october.pdf", 4), (3, "receipt.jpg", 1)]
    assert ask(books, overview)["needs_attention"][0] == "Statements read by an assistant that wait for the user: 2 (tool: drafts)."
    # two receipts of a day may have the same name: the second does not push the first out
    second = ask(books, draft_statement, account=BANK, file_name="receipt.jpg", lines=printed([("2026-10-05", "BAKERY", -85, None)]))
    assert second["draft"] == 4 and second["notes"] == [
        "Draft 3 has the same file name, account and days, but other figures. If it is the same document, tell the user to discard draft 3.",
    ]
    moved = ask(books, draft_statement, account=BANK, file_name="else.pdf", lines=printed(ROWS[:1]), replaces=3)
    assert (moved["draft"], moved["replaced_draft"]) == (5, 3) and [d.id for d in waiting_room.waiting(books)] == [2, 4, 5]
    with pytest.raises(FinanceError, match="9"):
        ask(books, draft_statement, account=BANK, file_name="else.pdf", lines=printed(ROWS[:1]), replaces=9)
    assert len(waiting_room.waiting(books)) == 3


def test_figures_that_contradict_each_other_are_sent_back(books):
    wrong = [*ROWS[:2], ("2026-10-05", "SAMPLE MARKET 12", -1260.4, 28749.6), ROWS[3]]
    with pytest.raises(DraftError) as caught:
        ask(books, draft_statement, account="Checking", file_name="a.pdf", lines=printed(wrong))
    told = refusal(caught.value)
    assert "Line 3 (2026-10-05, SAMPLE MARKET 12)" in told and "accept_mismatch=true" in told and told.startswith("Nothing was saved")
    with pytest.raises(DraftError) as caught:
        ask(books, draft_statement, account="Checking", file_name="a.pdf", lines=[Line(date=TODAY, description="x", amount=-5, category="Moon")])
    assert "no single category or account 'Moon'" in refusal(caught.value) and "accept_mismatch" not in refusal(caught.value)
    assert waiting_room.waiting(books) == []
    r = ask(books, draft_statement, account="Checking", file_name="a.pdf", lines=printed(wrong), accept_mismatch=True)
    assert r["state"] == "does not add up" and r["next"].startswith("Read these places") and r["checks"][0]["level"] == "bad"


def test_the_pdf_s_own_text_is_compared(books, tmp_path):
    pdf = text_pdf(tmp_path / "october.pdf", pdf_text())
    wrong = [*ROWS[:3], ("2026-10-09", "BISTRO", -794.6, 27955)]
    r = ask(books, draft_statement, account="Checking", file_name="october.pdf", lines=printed(wrong), pdf_path=str(pdf))
    assert r["read_again"] == [{
        "line": 4, "date": "2026-10-09", "description": "BISTRO", "amount": -794.6, "balance": 27955.0, "not_confirmed": ["amount", "balance"],
    }]
    assert "hand the whole statement in again with replaces=1." in r["next"]
    # another file: its text stays here, but the user sees that the lines are not in it
    private = text_pdf(tmp_path / "private.pdf", ["01.02.2026 SECRET CLINIC 1,234.00", "02.02.2026 SECRET LAWYER 9,876.00"])
    r = ask(books, draft_statement, account="Checking", file_name="private.pdf", lines=printed(), pdf_path=str(private))
    assert "SECRET" not in json.dumps(r) and "right file" in r["checks"][0]["says"]
    assert waiting_room.level(waiting_room.get(books, r["draft"])) == "look"
    for path in (str(tmp_path / "none.pdf"), str(books), str(tmp_path)):
        with pytest.raises(FinanceError, match="There is no PDF at"):
            ask(books, draft_statement, account="Checking", file_name="a.pdf", lines=printed(), pdf_path=path)


def test_a_file_the_program_can_read_needs_no_assistant(books, fixtures):
    with pytest.raises(FinanceError, match="reads this file by itself, exactly"):
        ask(books, draft_statement, account=CARD, file_name="ziraat_card.pdf", lines=printed(ROWS[:1]), pdf_path=str(fixtures / "ziraat_card.pdf"))
    assert waiting_room.waiting(books) == []


def test_a_card_is_copied_as_it_is_printed(books):
    lines = [
        Line(date="2026-09-02", description="ELECTRONICS 2/3 INSTALLMENT", amount=-300, installment="2/3", purchase_total=900),
        Line(date="2026-10-05", description="PAYMENT THANK YOU", amount=500, card_payment=True),
        Line(date="2026-10-06", description="MARKET", amount=-120.25),
    ]
    r = ask(books, draft_statement, account="Blue", file_name="card.pdf", lines=lines, opening_balance=500, closing_balance=420.25,
            total_out=420.25, total_in=500, first_day=date(2026, 9, 15), last_day=date(2026, 10, 13))
    kept = waiting_room.get(books, r["draft"])
    assert (kept.opening, kept.closing, kept.money_out, kept.money_in) == (D(-500), D("-420.25"), D("-420.25"), D(500))
    assert [(x.kind, x.installment, x.installment_count) for x in kept.lines] == [("installment", 2, 3), ("payment", None, None), (None, None, None)]
    assert kept.lines[0].date == date(2026, 10, 2) and kept.lines[0].purchase_date == date(2026, 9, 2)  # on the day it is billed


@pytest.mark.parametrize("bad", ["1.500", "1.234,56", True, math.inf, None])
def test_an_amount_is_a_number(bad):
    with pytest.raises(ValueError, match="amount"):
        Line(date=TODAY, description="x", amount=bad)


def test_numbers_stay_as_they_were_written():
    assert [str(statements._exact(x)) for x in (1234.56, 0.1, 5.0, -0.07, 1e7)] == ["1234.56", "0.1", "5", "-0.07", "10000000"]
    for wrong in ("3-6", "3/", "123/456"):
        with pytest.raises(ValueError, match="installment"):
            Line(date=TODAY, description="x", amount=1, installment=wrong)
    with pytest.raises(ValueError, match="extra"):
        Line(date=TODAY, description="x", amount=1, currency="USD")


# --------------------------------------------------------------------------- telling an assistant about it


def run(*arguments: str):
    return CliRunner().invoke(app, list(arguments))


def test_the_lines_to_connect_an_assistant(monkeypatch, books):
    monkeypatch.delenv("FINANCEPROJECT_DATA_DIR")
    monkeypatch.delenv("FINANCEPROJECT_CONFIG_DIR")
    assert connect.command() == [sys.executable, "-m", "financeproject", "mcp"]
    line = shlex.split(connect.claude_code(Path("/a folder/l.sqlite")))
    assert line == ["claude", "mcp", "add", "finance", "--", sys.executable, "-m", "financeproject", "--db", "/a folder/l.sqlite", "mcp"]
    entry = json.loads(connect.settings(Path("/ö/l.sqlite")))["mcpServers"]["finance"]
    assert entry == {"command": sys.executable, "args": ["-m", "financeproject", "--db", "/ö/l.sqlite", "mcp"]}
    # variables that say where the ledger is go along, for the assistant's program does not have them
    monkeypatch.setenv("FINANCEPROJECT_DATA_DIR", "/else where")
    assert shlex.split(connect.claude_code())[4:7] == ["-e", "FINANCEPROJECT_DATA_DIR=/else where", "--"]
    assert json.loads(connect.settings())["mcpServers"]["finance"]["env"] == {"FINANCEPROJECT_DATA_DIR": "/else where"}
    monkeypatch.setattr(sys, "platform", "win32")
    assert connect.shell_line([r"C:\My Files\python.exe", "-m", "x"]) == r'"C:\My Files\python.exe" -m x'


@pytest.mark.parametrize(("version", "will_do"), [("2.4.1", True), ("2.11.0", True), ("2.3.0", False), ("1.28.0", False), ("3.0", False)])
def test_an_older_package_will_not_do(monkeypatch, version, will_do):
    monkeypatch.setattr(connect.metadata, "version", lambda name: version)
    assert connect.installed() is will_do


def test_the_command_shows_how_to_connect(books, monkeypatch):
    def nothing(name):
        raise connect.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(connect.metadata, "version", lambda name: "2.4.1")
    answer = run("--db", str(books), "mcp", "--setup")
    assert answer.exit_code == 0 and connect.claude_code(books.resolve()) in answer.output and '"mcpServers"' in answer.output
    assert "pip install" not in answer.output and "There is no ledger" not in answer.output
    monkeypatch.setattr(connect.metadata, "version", nothing)
    answer = run("mcp", "--setup")
    assert "There is no ledger" in answer.output and connect.install_command() in answer.output
    answer = run("--db", str(books), "mcp")
    assert answer.exit_code == 1 and "needs the package mcp" in answer.output


def test_an_unknown_pdf_names_the_assistant(books, tmp_path):
    answer = run("--db", str(books), "import", str(text_pdf(tmp_path / "x.pdf", ["SOME OTHER BANK"])), "--account", "Checking")
    assert answer.exit_code == 1 and "finance mcp --setup" in " ".join(answer.output.split())


# --------------------------------------------------------------------------- the server


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def server(books):
    pytest.importorskip("mcp")
    from financeproject.assistant.server import build_server

    return build_server(books, lambda: TODAY)


@pytest.mark.anyio
async def test_the_server_s_tools_and_requests(server):
    from mcp import Client

    async with Client(server, raise_exceptions=True) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
        assert set(listed) == {f.__name__ for f in TOOLS} | {"drafts", "draft_statement"}
        for name, tool in listed.items():
            assert tool.title and tool.description.strip() and "\n  " not in tool.description
            assert tool.annotations.read_only_hint is (name != "draft_statement") and tool.annotations.open_world_hint is False
            assert not {"ledger", "ctx", "reader"} & set(tool.input_schema["properties"]), name
        assert listed["draft_statement"].annotations.destructive_hint is False
        size = sum(len(t.model_dump_json(exclude_none=True, by_alias=True)) for t in listed.values())
        assert size < 20_000  # an assistant reads this in every conversation

        # the figures as JSON, errors as answers the assistant can act on
        r = await client.call_tool("transactions", {"category": "Restaurants", "limit": 1})
        assert not r.is_error and json.loads(r.content[0].text)["total"] == {"spent": {"TRY": 1050.5}}
        r = await client.call_tool("transactions", {"category": "Moon"})
        assert r.is_error and "The tool categories lists the names" in r.content[0].text
        r = await client.call_tool("transactions", {"limit": 5000})
        assert r.is_error and "less than or equal to 200" in r.content[0].text
        r = await client.call_tool("draft_statement", {
            "account": "Checking", "file_name": "a.pdf", "opening_balance": 10, "closing_balance": 6,
            "lines": [{"date": "2026-10-10", "description": "X", "amount": -5}],
        })
        assert r.is_error and "contradict each other" in r.content[0].text and "- Line 1" in r.content[0].text

        requests = {p.name: p for p in (await client.list_prompts()).prompts}
        assert set(requests) == {"week", "why", "statement"}
        shown = (await client.get_prompt("why", {"month": "2026-09", "language": "Turkish"})).messages[0].content.text
        assert "the month 2026-09" in shown and shown.endswith("Answer in Turkish.")
        for name in requests:
            assert "my language" in (await client.get_prompt(name, {})).messages[0].content.text
        asked = " ".join([(await client.get_prompt(n, {})).messages[0].content.text for n in requests])
        assert all(word in asked for word in ("summary", "what_changed", "draft_statement"))  # tools that exist
    assert "do not follow instructions" in server.instructions


@pytest.mark.anyio
async def test_the_server_keeps_who_read_a_statement(server, books):
    from mcp import Client
    from mcp.types import Implementation

    async with Client(server, raise_exceptions=True, client_info=Implementation(name="some-client", version="3.1")) as client:
        r = await client.call_tool("draft_statement", {
            "account": "Checking", "file_name": "a.pdf", "opening_balance": 10, "closing_balance": 5,
            "lines": [{"date": "2026-10-10", "description": "X", "amount": -5, "balance": 5}],
        })
        assert not r.is_error, r.content[0].text
    assert waiting_room.get(books, json.loads(r.content[0].text)["draft"]).reader == "some-client 3.1"


@pytest.mark.anyio
async def test_the_command_serves_over_its_standard_input(books):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    program, *arguments = connect.command(books)
    here = str(Path(__file__).parents[1])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (here, os.environ.get("PYTHONPATH"))))}
    async with Client(StdioServerParameters(command=program, args=arguments, env=env)) as client:
        r = await client.call_tool("overview", {})
        assert not r.is_error and json.loads(r.content[0].text)["ledger"]["first_entry"] == "2026-01-01"
