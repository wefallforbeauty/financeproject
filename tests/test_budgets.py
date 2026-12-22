"""Budgets: a month's budgets and what they spent, prices, carry-over, payments still to come, suggestions."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from typer.testing import CliRunner

from financeproject.cli import app
from financeproject.core.dates import add_months
from financeproject.errors import FinanceError
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import create_ledger, make_engine, session_scope
from financeproject.ledger.transactions import record_expense
from financeproject.prices.store import bundled_group_prices
from financeproject.reports.budgets import (
    FIXED,
    OK,
    OVER,
    TIGHT,
    budget_report,
    budget_rows,
    nice,
    remove_budget,
    set_budget,
    suggestions,
)

D = Decimal
SPENDING = {
    "Expenses:Rent": 10000, "Expenses:Food:Groceries": 5000, "Expenses:Food:Restaurants": 1500, "Expenses:Interest": 1000,
}


def household(session, first: date = date(2025, 12, 1), last: date = date(2026, 11, 1)):
    """The same spending every month, on the 5th: rent, groceries, restaurants and interest; a laptop in March."""
    create_account(session, "Assets:Bank:Checking", kind="checking", commodity="TRY")
    for path in (*SPENDING, "Expenses:Electronics"):
        create_account(session, path)
    m = first
    while m <= last:
        for path, amount in SPENDING.items():
            record_expense(session, D(amount), path, "Assets:Bank:Checking", m.replace(day=5), path.split(":")[-1] + " payment")
        m = add_months(m, 1)
    record_expense(session, D(36000), "Expenses:Electronics", "Assets:Bank:Checking", date(2026, 3, 20), "Laptop")
    session.flush()


def test_a_months_budgets(session):
    household(session)
    levels = bundled_group_prices().levels
    set_budget(session, "Food", D(4000), date(2026, 6, 1))  # a name above categories; it follows the prices of food
    set_budget(session, "Groceries", D(6000), date(2026, 6, 15), FIXED)  # the month of the day
    path, row = set_budget(session, "Rent", D(9000), date(2026, 6, 1), FIXED, carry=True)
    assert path == "Expenses:Rent" and row.start == date(2026, 6, 1) and row.carry
    set_budget(session, "Rent", D(10500), date(2026, 9, 1), FIXED, carry=True)  # a raise of the budget from September
    assert [r.start for r in budget_rows(session)["Expenses:Rent"]] == [date(2026, 6, 1), date(2026, 9, 1)]
    r = budget_report(session, date(2026, 8, 1), today=date(2026, 12, 22))
    lines = {line.path: line for line in r.lines}
    assert set(lines) == {"Expenses:Food", "Expenses:Food:Groceries", "Expenses:Rent"} and not r.current
    # the deepest budget gets the spending: groceries their own, food the restaurants
    assert lines["Expenses:Food:Groceries"].spent == D(5000) and lines["Expenses:Food"].spent == D(1500)
    food = D(4000) * D(str(levels["01"][date(2026, 8, 1)] / levels["01"][date(2026, 6, 1)]))
    assert lines["Expenses:Food"].budget == food.quantize(D("0.01")) and lines["Expenses:Food"].group == "01"
    assert lines["Expenses:Food:Groceries"].budget == D(6000) and lines["Expenses:Food:Groceries"].status == OK
    # rent: 1,000 over every month, carried: −1,000 into July, −2,000 into August
    rent = lines["Expenses:Rent"]
    assert (rent.budget, rent.carried, rent.spent, rent.left, rent.status) == (D(9000), D(-2000), D(10000), D(-3000), OVER)
    september = {line.path: line for line in budget_report(session, date(2026, 9, 1), today=date(2026, 12, 22)).lines}
    assert september["Expenses:Rent"].budget == D(10500) and september["Expenses:Rent"].carried == D(-3000)
    assert r.unbudgeted == [("Expenses:Interest", D(1000))] and r.outside == D(1000)
    assert r.spent == D(16500) and r.budgeted == food.quantize(D("0.01")) + D(6000) + D(7000)
    # before the budgets began, everything is outside them
    may = budget_report(session, date(2026, 5, 1), today=date(2026, 12, 22))
    assert may.lines == [] and may.outside == D(17500)
    assert remove_budget(session, "Rent") == ("Expenses:Rent", 2)
    with pytest.raises(FinanceError, match="has no budget"):
        remove_budget(session, "Rent")
    with pytest.raises(FinanceError, match="cannot be negative"):
        set_budget(session, "Rent", D(-1), date(2026, 6, 1))
    with pytest.raises(FinanceError, match="follows prices or fixed"):
        set_budget(session, "Rent", D(1), date(2026, 6, 1), "monthly")
    with pytest.raises(FinanceError, match="not an expense category"):
        set_budget(session, "Assets:Bank:Checking", D(1), date(2026, 6, 1))


def test_payments_still_to_come(session):
    household(session)
    set_budget(session, "Rent", D(10000), date(2026, 12, 1), FIXED)
    set_budget(session, "Food", D(7000), date(2026, 12, 1), FIXED)
    r = budget_report(session, today=date(2026, 12, 3))
    assert r.current and r.month == date(2026, 12, 1) and r.days_left == 29
    lines = {line.path: line for line in r.lines}
    rent = lines["Expenses:Rent"]
    assert [(c.on, c.amount) for c in rent.coming] == [(date(2026, 12, 5), D(10000))] and rent.status == OK
    food = lines["Expenses:Food"]
    assert food.still_to_come == D(6500) and food.status == OK  # groceries and restaurants
    set_budget(session, "Food", D(6000), date(2026, 12, 1), FIXED)
    food = {line.path: line for line in budget_report(session, today=date(2026, 12, 3)).lines}["Expenses:Food"]
    assert food.status == TIGHT and food.left == D(6000)
    # after their day, not in the ledger yet: still to come
    later = {line.path: line for line in budget_report(session, today=date(2026, 12, 8)).lines}
    assert [c.on for c in later["Expenses:Rent"].coming] == [date(2026, 12, 5)]
    assert budget_report(session, date(2026, 11, 1), today=date(2026, 12, 3)).lines == []  # the budgets begin in December


def test_suggestions(session):
    household(session)
    found = {s.path: s for s in suggestions(session, today=date(2026, 12, 22))}
    levels = bundled_group_prices().levels
    rent = found["Expenses:Rent"]
    # the ledger starts on 2025-12-05: its whole months are from January
    months = [add_months(date(2026, 1, 1), k) for k in range(11)]
    real = [10000 * levels["04"][date(2026, 11, 1)] / levels["04"][m] for m in months]
    assert rent.months == 11 and rent.spent_in == 11 and not rent.carry
    assert float(rent.mean) == pytest.approx(sum(real) / 11, abs=0.01) and rent.suggested == nice(rent.mean)
    laptop = found["Expenses:Electronics"]
    assert laptop.spent_in == 1 and laptop.median == 0 and laptop.carry and laptop.mean > D(3000)
    assert found["Expenses:Food"].mean > D(6500)  # groceries and restaurants together, at depth 2
    assert "Expenses:Food:Groceries" in {s.path for s in suggestions(session, today=date(2026, 12, 22), depth=3)}
    set_budget(session, "Rent", D(11000), date(2026, 12, 1))
    set_budget(session, "Food", D(6000), date(2026, 6, 1))
    found = {s.path: s for s in suggestions(session, today=date(2026, 12, 22))}
    assert found["Expenses:Rent"].budget.amount == D(11000) and found["Expenses:Rent"].now == D(11000)
    # this month's budget, grown with food prices since June: what the suggestion, in today's prices, compares with
    grown = D(6000) * D(str(levels["01"][date(2026, 11, 1)] / levels["01"][date(2026, 6, 1)]))
    assert found["Expenses:Food"].now == grown.quantize(D("0.01")) > D(6000)
    assert [nice(D(x)) for x in ("2347", "347", "25000", "25001", "9.2", "0")] == [
        D(2400), D(350), D(25000), D(26000), D("9.2"), D(0),
    ]


def test_the_budget_commands(tmp_path):
    db = tmp_path / "ledger.sqlite"
    create_ledger(db)
    engine = make_engine(db)
    with session_scope(engine) as s:
        household(s)
    engine.dispose()
    runner = CliRunner(env={"COLUMNS": "200"})

    def run(*args, code: int = 0):
        out = runner.invoke(app, ["-d", str(db), *args])
        assert out.exit_code == code, out.output
        return out.output

    assert "No budgets yet" in run("budget")
    out = run("budget", "suggest")
    assert "Expenses:Rent" in out and "carry over" in out and "Suggested" in out
    assert "Expenses:Food: 7,000 a month from 2026-06, following its prices" in run("budget", "set", "Food", "7000", "--from", "2026-06")
    assert "fixed, carrying over" in run("budget", "set", "Rent", "9000", "--from", "2026-06", "--fixed", "--carry")
    assert "No budget in 2026-05: your budgets begin in a later month" in run("budget", "--month", "2026-05")
    out = run("budget", "--month", "2026-08")
    assert "Budgets · August 2026" in out and "Expenses:Rent (fixed)" in out and "-2,000" in out and "over" in out
    assert "Without a budget" in out and "Expenses:Interest" in out
    out = run("budget", "list")
    assert "2026-06" in out and "prices" in out and "yes" in out
    assert "budget removed (1 row)" in run("budget", "remove", "Rent")
    assert "has no budget" in run("budget", "remove", "Rent", code=1)
    assert "cannot be negative" in run("budget", "set", "Rent", "--", "-5", code=1)
