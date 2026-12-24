"""The summary of a week or a month: its days, what is compared with what, and that it reads the same afterwards."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
import summary_bench as bench
from hypothesis import given
from hypothesis import strategies as st
from typer.testing import CliRunner

from financeproject.cli import app
from financeproject.core.compare import compare, rank
from financeproject.demo import build_demo, synthetic_prices
from financeproject.errors import FinanceError
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import create_ledger, init_db, make_engine, session_scope
from financeproject.ledger.loans import add_loan, record_payment
from financeproject.ledger.models import ImportBatch, Transaction
from financeproject.ledger.transactions import (
    opening_balance,
    record_expense,
    record_income,
)
from financeproject.prices.store import load_index, upsert_price
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports.budgets import FIXED, OVER, set_budget
from financeproject.reports.context import load_market_data
from financeproject.reports.income import income_statement
from financeproject.reports.summary import (
    MONTH,
    WEEK,
    earlier,
    last_whole,
    period_of,
    summary,
)

D = Decimal
BANK = "Assets:Bank:Checking"
TODAY = date(2026, 6, 24)  # a Wednesday
JUNE_15 = period_of(WEEK, date(2026, 6, 15), TODAY)


# --------------------------------------------------------------------------- the comparison


amounts = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False)
tables = st.dictionaries(st.sampled_from("abcdef"), amounts, max_size=6)


@given(tables, st.lists(tables, min_size=1, max_size=12))
def test_the_parts_of_a_difference_add_up_to_it(now, past):
    c = compare(now, past)
    assert sum(p.difference for p in c.parts) == pytest.approx(c.difference, abs=1e-6)
    assert {p.key for p in c.parts} == set(now).union(*past) and c.count == len(past)
    sizes = [abs(p.difference) for p in c.parts]
    assert sizes == sorted(sizes, reverse=True)
    assert 0 <= c.rank <= c.count
    assert rank(c.now, c.past) + rank(-c.now, [-x for x in c.past]) == c.count  # below and above are all there are


def test_a_rank_counts_an_equal_period_half():
    assert rank(5, [1, 2, 5, 9]) == 2.5 and rank(0, [0, 0]) == 1 and rank(1, []) == 0
    with pytest.raises(ValueError, match="no earlier period"):
        compare({"a": 1.0}, [])


# --------------------------------------------------------------------------- the days


def test_the_days_of_a_week_and_a_month():
    assert (JUNE_15.start, JUNE_15.end, JUNE_15.days) == (date(2026, 6, 15), date(2026, 6, 21), 7)
    assert not JUNE_15.partial and JUNE_15.ahead == date(2026, 6, 22)
    # every day of it gives the same week; the one that is over is the one before today's, also on a Monday or a Sunday
    assert {period_of(WEEK, date(2026, 6, d), TODAY) for d in range(15, 22)} == {JUNE_15}
    assert {last_whole(WEEK, date(2026, 6, d)) for d in range(22, 29)} == {JUNE_15}
    now = period_of(WEEK, TODAY, TODAY)
    assert (now.start, now.end, now.last) == (date(2026, 6, 22), TODAY, date(2026, 6, 28))
    assert now.partial and now.days == 3 and now.ahead == TODAY  # today is still to come
    assert earlier(now, 2) == period_of(WEEK, date(2026, 6, 10), date(2026, 6, 10))  # Monday to Wednesday too
    assert last_whole(MONTH, TODAY) == period_of(MONTH, date(2026, 5, 9), TODAY)
    march = period_of(MONTH, date(2026, 3, 30), date(2026, 3, 30))
    assert march.partial and march.days == 30
    assert (earlier(march, 1).start, earlier(march, 1).end) == (date(2026, 2, 1), date(2026, 2, 28))  # as far as it goes
    assert earlier(period_of(MONTH, date(2026, 3, 1), TODAY), 1).end == date(2026, 2, 28)
    with pytest.raises(FinanceError, match="has not begun"):
        period_of(WEEK, date(2026, 6, 29), TODAY)
    with pytest.raises(FinanceError, match="a week or a month"):
        period_of("year", TODAY, TODAY)


# --------------------------------------------------------------------------- a household worked out by hand


def household(session, last: date = TODAY):
    """1,000 of groceries every Wednesday, a rent of 10,000 on the 17th, a salary on the 1st; a bistro twice."""
    create_account(session, BANK, kind="checking", commodity="TRY")
    for path in ("Expenses:Food:Groceries", "Expenses:Food:Restaurants", "Expenses:Rent", "Income:Salary"):
        create_account(session, path)
    opening_balance(session, BANK, D(50000), date(2026, 3, 2))
    spent = [(date(2026, 3, 4) + timedelta(days=7 * k), "MARKET", "Expenses:Food:Groceries", D(1000)) for k in range(17)]
    spent += [(date(2026, m, 17), "LANDLORD", "Expenses:Rent", D(10000)) for m in (3, 4, 5, 6)]
    spent += [(date(2026, 4, 10), "BISTRO", "Expenses:Food:Restaurants", D(300)),
              (date(2026, 6, 20), "BISTRO", "Expenses:Food:Restaurants", D(600))]
    for on, payee, path, amount in sorted(spent):
        if on <= last:
            record_expense(session, amount, path, BANK, on, payee)
    for m in (4, 5, 6):
        record_income(session, D(20000), "Income:Salary", BANK, date(2026, m, 1), "EMPLOYER")
    session.flush()


def test_a_week_is_compared_by_its_everyday_spending(session):
    household(session)
    r = summary(session, JUNE_15)
    assert (r.income, r.spending, r.everyday, r.saved) == (0, D(11600), D(1600), D(-11600))
    # the groceries come every week, so they are part of every week, although a series; the rent is not
    assert [(p.label, p.amount, p.on) for p in r.regular] == [("LANDLORD", D(10000), date(2026, 6, 17))]
    assert [(p.label, p.cost) for p in r.largest] == [("MARKET", D(1000)), ("BISTRO", D(600))]
    c = r.comparison
    # the ledger's first expense is on Wednesday 4 March, so the whole weeks begin on the 9th: 14 up to the 14th of June
    assert c.count == 14 and c.now == 1600 and c.average == pytest.approx((14 * 1000 + 300) / 14)
    assert c.rank == 14 and [(p.key, p.now, round(p.average, 6)) for p in c.parts] == [
        ("Expenses:Food:Restaurants", 600, round(300 / 14, 6)), ("Expenses:Food:Groceries", 1000, 1000),
    ]
    assert r.behind["Expenses:Food:Restaurants"] == [("BISTRO", D(600), 1)] and "Expenses:Rent" not in r.behind
    assert (r.cash.start_value, r.cash.end_value) == (D(50000) + 60000 - 30000 - 15000 - 300, D(53100))
    assert r.worth.change == r.saved
    assert [n.code for n in r.notes] == ["no_cpi"] and r.prices_to is None
    # what comes next: the market on Wednesday; the salary is after the seven days
    assert [(u.on, u.label) for u in r.coming] == [(date(2026, 6, 24), "MARKET")] and r.missing == []
    assert r.outlook is not None and r.outlook.origin == date(2026, 6, 21)


def test_a_month_is_compared_by_all_of_its_spending(session):
    household(session)
    r = summary(session, period_of(MONTH, date(2026, 5, 1), TODAY))
    assert r.spending == D(14000) == income_statement(session, date(2026, 5, 1), date(2026, 5, 1)).total_expenses()
    assert r.income == D(20000) and r.everyday == D(4000)
    assert r.comparison is None and [str(n) for n in r.notes] == ["A comparison needs at least 3 earlier months; the ledger has 1."]
    # a month later there are April and May (March is not whole); a fourth would make three
    session.expire_all()
    for k in range(9):
        record_expense(session, D(1000), "Expenses:Food:Groceries", BANK, date(2026, 7, 1) + timedelta(days=7 * k), "MARKET")
    july = summary(session, period_of(MONTH, date(2026, 7, 1), date(2026, 8, 27)))
    c = july.comparison
    # April: 5 markets, the rent and the bistro; May: 4 and the rent; June: 4, the rent and the bistro
    assert c.past == (14600, 14000, 15300) and c.now == 5000 and c.rank == 0
    assert c.parts[0].key == "Expenses:Rent" and c.parts[0].difference == -10000
    assert [(u.label, u.on, u.late) for u in july.missing] == [("LANDLORD", date(2026, 7, 17), True)]


def test_earlier_spending_is_put_in_the_same_prices(session):
    load_bundled_cpi(session)
    household(session)
    r = summary(session, JUNE_15)
    index = load_index(session)
    level = load_market_data(session).deflator.level
    end = level(date(2026, 6, 21))
    markets = [date(2026, 3, 11) + timedelta(days=7 * k) for k in range(14)]
    average = (sum(1000 * end / level(d) for d in markets) + 300 * end / level(date(2026, 4, 10))) / 14
    assert r.comparison.average == pytest.approx(average) and average > 1021.43
    assert r.comparison.now == 1600 and r.prices_to == max(index) and r.notes == []


def test_the_comparison_leans_to_no_side():
    """tests/summary_bench.py on a few households; docs/METHOD.md §39 has the table of many more."""
    found = bench.run(range(3), weeks=6, months=3)
    for kind, count in ((WEEK, 18), (MONTH, 9)):
        level, paid = found[kind, bench.PRICES], found[kind, bench.AS_PAID]
        assert len(level) == len(paid) == count and all(0 <= rank <= n for rank, n, _ in level + paid)
        # rising prices make every week and month look dear, unless earlier spending is put in the same prices
        assert all(a[2] < b[2] and a[0] <= b[0] for a, b in zip(level, paid))
    assert bench.places([(k, 52, 0.0) for k in range(53)]) == pytest.approx(
        {"highest": 5 / 53, "lowest": 5 / 53, "even": 5 / 53, "over": 0.0, "difference": 0.0}
    )


def test_a_week_that_is_not_over_and_weeks_without_entries(session):
    household(session)
    now = summary(session, period_of(WEEK, TODAY, TODAY))
    # up to Wednesday: the market of the day; of the earlier weeks the same three days
    assert now.spending == D(1000) and now.comparison.now == 1000 and now.comparison.past[0] == 11000 - 10000
    assert [n.code for n in now.notes] == ["week_open", "no_cpi"] and now.period.days == 3
    monday = summary(session, period_of(WEEK, date(2026, 6, 22), date(2026, 6, 22)))
    assert monday.comparison is None and monday.notes[-1].code == "empty"
    # three weeks nobody entered anything in are not weeks without spending
    for tx in session.query(Transaction).filter(Transaction.date > date(2026, 4, 19), Transaction.date < date(2026, 5, 11)):
        session.delete(tx)
    session.flush()
    r = summary(session, JUNE_15)
    assert r.comparison.count == 11 and r.comparison.average == pytest.approx((11 * 1000 + 300) / 11)
    assert "Earlier weeks without a single entry are left out of the comparison (3)." in [str(n) for n in r.notes]


def test_a_ledger_that_stops_before_the_week_does(session):
    household(session, last=date(2026, 6, 16))
    r = summary(session, JUNE_15)
    assert [str(n) for n in r.notes][0] == "The ledger's last entry is of 2026-06-10: what was paid since then is not in this summary."
    assert r.comparison is None  # nothing entered is not nothing spent
    assert [(u.label, u.on) for u in r.missing] == [("LANDLORD", date(2026, 6, 17)), ("MARKET", date(2026, 6, 17))]
    with pytest.raises(FinanceError, match="no transactions up to 2026-03-01"):
        summary(session, period_of(WEEK, date(2026, 2, 25), TODAY))


def test_a_loan_payment_costs_its_interest(session):
    household(session)
    create_account(session, "Liabilities:Loan:Car", kind="vehicle_loan", commodity="TRY")
    create_account(session, "Expenses:Interest")
    loan = add_loan(
        session, "Car", "Liabilities:Loan:Car", principal=D(12000), monthly_rate=D("0.03"), count=12,
        first_due=date(2026, 6, 18), opening_on=date(2026, 5, 18), interest_account="Expenses:Interest",
    )
    record_payment(session, loan, date(2026, 6, 18), BANK)
    r = summary(session, JUNE_15)
    car = r.regular[-1]
    assert car.label == "Car: installment 1" and car.cost < D(1000) < car.amount
    assert r.spending == D(11600) + car.cost and r.everyday == D(1600)
    assert r.worth.change == -r.spending and r.cash.end_value == D(53100) - car.amount


def test_what_was_not_read_and_what_is_over_its_budget(session):
    household(session)
    account = session.query(ImportBatch).count()
    assert account == 0 and summary(session, JUNE_15).unread == []
    bank = create_account(session, "Assets:Bank:Other", kind="checking", commodity="TRY")
    batch = ImportBatch(file_name="a.xlsx", source="Bank xlsx", account=bank, added=0, statement_end=date(2026, 6, 18))
    session.add(batch)
    session.flush()
    assert summary(session, JUNE_15).unread == [("Assets:Bank:Other", date(2026, 6, 18))]
    batch.statement_end = date(2026, 6, 21)
    session.flush()
    assert summary(session, JUNE_15).unread == []
    batch.statement_end = date(2026, 1, 21)  # long ago: kept by hand since
    session.flush()
    assert summary(session, JUNE_15).unread == []
    set_budget(session, "Food", D(3500), date(2026, 6, 1), FIXED)
    r = summary(session, JUNE_15)
    # to the 21st: three markets and the bistro; the market of the 24th is still to come, not spent
    (food,) = r.budgets.lines
    assert food.spent == D(3600) and food.status == OVER and [c.on for c in food.coming] == [date(2026, 6, 24)]


# --------------------------------------------------------------------------- reading back


def _facts(r) -> dict:
    def flat(d):
        return {k: float(v) for k, v in d.items()}

    return {
        "money": (r.income, r.spending, r.everyday, r.income_by, r.spending_by, r.uncategorized),
        "parts": [(p.key, round(p.now, 6), round(p.average, 6)) for p in r.comparison.parts],
        "past": [round(x, 6) for x in r.comparison.past],
        "paid": [(p.on, p.label, p.amount, p.cost) for p in r.regular + r.largest],
        "next": [(u.on, u.label, u.amount, u.note) for u in r.missing + r.coming],
        "bills": [(k.on, k.label, round(k.amount, 6), k.more) for k in r.bills],
        "unusual": [(f.on, f.label, f.kind, f.basis) for f in r.unusual.findings],
        "budgets": [(line.path, line.spent, line.available, line.still_to_come) for line in r.budgets.lines],
        "cash": (float(r.cash.start_value), float(r.cash.end_value), flat(r.cash.flows)),
        "worth": (float(r.worth.end_value), flat(r.worth.flows), flat(r.worth.revaluation)),
        "lowest": (r.outlook.lowest.day, round(r.outlook.lowest.median, 4)),
    }


def test_a_past_week_reads_the_same_whatever_came_after():
    engine = make_engine(":memory:")
    init_db(engine)
    start, end = date(2025, 1, 1), date(2026, 3, 20)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
        for q in synthetic_prices(start - timedelta(days=7), end):
            upsert_price(s, q.commodity, q.quote, q.on, q.value, q.source)
        market = load_market_data(s)
        build_demo(s, start, end, market.book, market.deflator)
        periods = [period_of(WEEK, date(2026, 1, 14), end), period_of(MONTH, date(2026, 1, 1), end)]
        before = [_facts(summary(s, p)) for p in periods]
        for tx in s.query(Transaction).filter(Transaction.date > date(2026, 1, 31)).all():
            s.delete(tx)
        s.flush()
        assert _facts(summary(s, periods[1])) == before[1]
        for tx in s.query(Transaction).filter(Transaction.date > periods[0].end).all():
            s.delete(tx)
        s.flush()
        assert _facts(summary(s, periods[0])) == before[0]
        assert before[0]["bills"] == [] and before[1]["bills"] and before[0]["budgets"] and before[1]["unusual"] is not None
    engine.dispose()


# --------------------------------------------------------------------------- the commands


def test_the_week_and_month_commands(tmp_path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "160")
    db = tmp_path / "ledger.sqlite"
    create_ledger(db)
    engine = make_engine(db)
    with session_scope(engine) as s:
        household(s)
        set_budget(s, "Food", D(3500), date(2026, 6, 1), FIXED)
    engine.dispose()

    def run(*args):
        result = CliRunner().invoke(app, ["-d", str(db), *args])
        return result.exit_code, " ".join(result.output.split())

    code, text = run("week", "2026-06-18")
    assert code == 0 and "The week of 2026-06-15 – 2026-06-21" in text
    assert "Spent 11,600.00 TRY 1,600.00 everyday, 10,000.00 regular" in text
    assert "more than in 14 of the 14" in text and "in today's prices with the CPI to 2026-09" in text
    assert "2026-06-17 LANDLORD 10,000.00" in text and "2026-06-24 MARKET -1,000.00 TRY" in text
    assert "Expenses:Food: over by 100 (spent 3,600 of 3,500)" in text and "saved -11,600" in text
    code, text = run("month", "2026-05")
    assert code == 0 and "The month of May 2026" in text and "Salary" in text
    assert "A comparison needs at least 3 earlier months; the ledger has 1." in text
    code, text = run("week", "2099-01-01")
    assert code == 1 and "has not begun" in text
    assert run("week")[0] == 0 and run("month")[0] == 0  # the last ones that are over, whenever this is run
