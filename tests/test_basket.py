"""Your inflation: the household's basket by the CPI's groups, its index next to the CPI's, the groups of categories."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from typer.testing import CliRunner

from financeproject.cli import app
from financeproject.core import coicop
from financeproject.core.dates import add_months
from financeproject.errors import AccountNotFound, AmbiguousAccount, FinanceError
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import create_ledger, make_engine, session_scope
from financeproject.ledger.transactions import record_expense
from financeproject.prices.store import bundled_group_prices
from financeproject.reports.basket import (
    choose_group,
    chosen_groups,
    expense_category,
    personal_inflation,
)

D = Decimal
SPENDING = {"Expenses:Rent": 10000, "Expenses:Food:Groceries": 5000, "Expenses:Interest": 1000, "Expenses:Gifts": 500}
TODAY = date(2026, 12, 22)


def household(session, first: date = date(2024, 12, 1), last: date = date(2026, 11, 1), rent_from: date | None = None):
    """The same spending every month from ``first`` to ``last``: rent, groceries, interest and gifts."""
    create_account(session, "Assets:Bank:Checking", kind="checking", commodity="TRY")
    for path in SPENDING:
        create_account(session, path)
    m = first
    while m <= last:
        for path, amount in SPENDING.items():
            if path == "Expenses:Rent" and rent_from and m < rent_from:
                continue
            record_expense(session, D(amount), path, "Assets:Bank:Checking", m.replace(day=5 if m != first else 1), path)
        m = add_months(m, 1)
    session.flush()


def expected_index(weights_by_year: dict[int, dict[str, float]], start: date, end: date) -> dict[date, float]:
    """The chained index, worked out step by step from the levels of the groups."""
    levels = bundled_group_prices().levels
    out = {start: 100.0}
    link, level = start, 100.0
    m = add_months(start, 1)
    while m <= end:
        w = weights_by_year[m.year]
        out[m] = level * sum(s * levels[g][m] / levels[g][link] for g, s in w.items())
        if m.month == 12:
            link, level = m, out[m]
        m = add_months(m, 1)
    return out


def test_your_inflation_from_a_whole_year_before(session):
    household(session)
    r = personal_inflation(session, today=TODAY)
    levels = bundled_group_prices().levels
    assert r.month == date(2026, 11, 1) and r.first == date(2024, 12, 1) and r.source == "bundled"
    # the basket of 2026 is the spending of 2025: rent, groceries and the gifts (which move with the CPI); the
    # interest is not in it
    b = r.basket
    assert b.year == 2026 and b.own_year and b.months[0] == date(2025, 1, 1) and len(b.months) == 12
    assert b.shares == pytest.approx({"04": 10000 / 15500, "01": 5000 / 15500, "cpi": 500 / 15500})
    year = [date(2025, k, 1) for k in range(1, 13)]
    carried = {g: s * levels[g][date(2025, 12, 1)] / (sum(levels[g][m] for m in year) / 12) for g, s in b.shares.items()}
    assert b.weights == pytest.approx({g: v / sum(carried.values()) for g, v in carried.items()})
    # its index, chained in December: the basket of 2025 is the ledger's first twelve months (2024-12 – 2025-11)
    weights = {2025: personal_basket_weights(r, 2025, session), 2026: b.weights}
    index = expected_index(weights, date(2024, 12, 1), date(2026, 11, 1))
    assert r.change == pytest.approx(index[date(2026, 11, 1)] / index[date(2025, 11, 1)] - 1, abs=1e-12)
    assert r.cpi_change == pytest.approx(levels["cpi"][date(2026, 11, 1)] / levels["cpi"][date(2025, 11, 1)] - 1)
    assert sum(row.yours_part for row in r.rows) == pytest.approx(r.change, abs=1e-12)
    assert sum(row.cpi_part or 0 for row in r.rows) == pytest.approx(r.cpi_change, abs=3e-4)
    rows = {row.group: row for row in r.rows}
    assert set(rows) == {*coicop.CODES, "cpi"} and rows["cpi"].cpi is None and rows["02"].yours == 0
    assert rows["04"].change == pytest.approx(levels["04"][date(2026, 11, 1)] / levels["04"][date(2025, 11, 1)] - 1)
    # the months shown: 24 at least, back to before the ledger
    assert len(r.months) == 24 and r.months[0] == date(2024, 12, 1)
    codes = [code for code, _ in r.notes]
    assert codes == ["basket_year", "priced_back", "left_out", "unknown"]
    notes = dict(r.notes)
    assert notes["left_out"]["share"] == pytest.approx(1000 / 16500) and notes["unknown"]["share"] == pytest.approx(500 / 16500)
    paths = {c.path: c for c in r.categories}
    assert paths["Expenses:Interest"].group == "none" and not paths["Expenses:Gifts"].chosen
    assert r.spent == D(16500 * 12) and r.left_out == D(12000) and r.unknown == D(6000)


def personal_basket_weights(r, year: int, session) -> dict[str, float]:
    """The weights of ``year`` as the module makes them: the ledger's first twelve months, carried to the December
    before."""
    levels = bundled_group_prices().levels
    months = [add_months(date(2024, 12, 1), k) for k in range(12)]
    shares = {"04": 10000 / 15500, "01": 5000 / 15500, "cpi": 500 / 15500}
    return coicop.price_updated(shares, levels, months, date(year - 1, 12, 1))


def test_choosing_the_groups(session):
    household(session)
    before = personal_inflation(session, today=TODAY)
    path, code = choose_group(session, "Rent", "none")
    assert path == "Expenses:Rent" and code == "none" and chosen_groups(session) == {"Expenses:Rent": "none"}
    after = personal_inflation(session, today=TODAY)
    assert after.basket.shares == pytest.approx({"01": 5000 / 5500, "cpi": 500 / 5500})
    assert after.change != before.change and dict(after.notes)["left_out"]["share"] == pytest.approx(11000 / 16500)
    choose_group(session, "Food", "11")  # a name above a category, not an account of its own: groceries follow it
    assert {c.path: (c.group, c.chosen) for c in personal_inflation(session, today=TODAY).categories}[
        "Expenses:Food:Groceries"
    ] == ("11", True)
    choose_group(session, "Groceries", "gıda")
    choose_group(session, "Rent", None)
    assert chosen_groups(session) == {"Expenses:Food": "11", "Expenses:Food:Groceries": "01"}
    assert personal_inflation(session, today=TODAY).change == pytest.approx(before.change)
    with pytest.raises(FinanceError, match="Unknown group"):
        choose_group(session, "Rent", "15")
    create_account(session, "Income:Interest")
    create_account(session, "Expenses:Interest:Card")
    create_account(session, "Expenses:Home:Groceries")
    assert expense_category(session, "Card") == "Expenses:Interest:Card"
    assert expense_category(session, "interest") == "Expenses:Interest"  # among the expenses only
    with pytest.raises(AmbiguousAccount):
        expense_category(session, "Groceries")
    with pytest.raises(AccountNotFound, match="No expense category"):
        expense_category(session, "Salary")
    with pytest.raises(FinanceError, match="not an expense category"):
        choose_group(session, "Assets:Bank:Checking", "01")


def test_a_ledger_that_starts_late(session):
    household(session, first=date(2026, 3, 1), rent_from=date(2026, 6, 1))
    r = personal_inflation(session, today=TODAY)
    # no whole year before: the basket is the months the ledger has, all of them (fewer than twelve)
    assert not r.basket.own_year and r.basket.months[0] == date(2026, 3, 1) and r.basket.months[-1] == date(2026, 11, 1)
    spent = {"04": 10000 * 6, "01": 5000 * 9, "cpi": 500 * 9}
    assert r.basket.shares == pytest.approx({g: v / sum(spent.values()) for g, v in spent.items()})
    assert [code for code, _ in r.notes][:2] == ["basket_first", "priced_back"]
    assert len(r.months) == 24 and r.months[0] == date(2024, 12, 1)
    assert personal_inflation(session, date(2026, 6, 1), today=TODAY).month == date(2026, 6, 1)
    # a month after the last of the groups' prices shows the last one
    assert personal_inflation(session, date(2027, 3, 1), today=TODAY).month == date(2026, 11, 1)
    with pytest.raises(FinanceError, match="choose a month from 2006-12"):
        personal_inflation(session, date(2005, 6, 1), today=TODAY)


def test_too_little_spending(session):
    household(session, first=date(2026, 10, 1))
    with pytest.raises(FinanceError, match="at least 3 whole months"):
        personal_inflation(session, today=TODAY)


def test_only_interest_is_no_basket(session):
    create_account(session, "Assets:Bank:Checking", kind="checking", commodity="TRY")
    create_account(session, "Expenses:Interest")
    for k in range(6):
        record_expense(session, D(100), "Expenses:Interest", "Assets:Bank:Checking", date(2026, 3 + k, 1), "x")
    with pytest.raises(FinanceError, match="No spending to weigh"):
        personal_inflation(session, today=TODAY)


# --------------------------------------------------------------------------- the commands


def test_the_inflation_and_basket_commands(tmp_path):
    db = tmp_path / "ledger.sqlite"
    create_ledger(db)
    engine = make_engine(db)
    with session_scope(engine) as s:
        household(s)
    engine.dispose()
    runner = CliRunner(env={"COLUMNS": "200"})

    def run(*args):
        out = runner.invoke(app, ["-d", str(db), *args])
        assert out.exit_code == 0, out.output
        return out.output

    out = run("inflation", "--months", "3")
    assert "Your inflation over the 12 months to November 2026" in out and "04 Housing, water" in out
    assert "Moves with the CPI as a whole" in out and "September 2026" in out and "Note: Your weights of 2026" in out
    out = run("basket")
    assert "Your basket of 2026 · spending of 2025-01 – 2025-12 (12 months)" in out
    assert "Not in the basket" in out and "not known" in out and "from its name" in out
    assert "Expenses:Rent: Not in the basket" in run("basket", "set", "Rent", "none")
    assert "chosen" in run("basket")
    assert "Expenses:Rent: from its name, 04 Housing" in run("basket", "reset", "Rent")
    out = runner.invoke(app, ["-d", str(db), "basket", "set", "Rent", "99"])
    assert out.exit_code == 1 and "Unknown group '99'" in out.output
