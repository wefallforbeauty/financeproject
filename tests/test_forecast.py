"""Cash-flow forecasting (06) on a ledger: what the plan is made of, that it knows nothing of what came after its
origin, the forecast, and the backtest.

The made-up household of ``financeproject.demo`` is the test bench because its flows have a known shape: a salary on
the 1st, a rent on the 3rd, bills on the 9th to the 12th, a loan installment on the 20th, a card whose statement
closes at the end of the month and is paid on the 15th together with the installments of that month. The checks are
that the plan finds that shape, and against what the ledger says happened afterwards.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pytest

from financeproject.core import forecast as fc
from financeproject.demo import build_demo, synthetic_prices
from financeproject.errors import FinanceError
from financeproject.ledger.accounts import create_account, find_account
from financeproject.ledger.db import init_db, make_engine, session_scope
from financeproject.ledger.models import Transaction
from financeproject.ledger.queries import account_balance
from financeproject.ledger.transactions import (
    opening_balance,
    record_expense,
    record_income,
    record_transfer,
)
from financeproject.prices.store import upsert_price
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports import forecast as rf
from financeproject.reports.context import load_market_data

D = Decimal
START, END = date(2025, 1, 1), date(2026, 9, 30)
"""The bundled CPI ends in September 2026: after it the demo's amounts stop growing."""


def build(start: date = START, end: date = END):
    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
        for q in synthetic_prices(start - timedelta(days=7), end):
            upsert_price(s, q.commodity, q.quote, q.on, q.value, q.source)
        market = load_market_data(s)
        build_demo(s, start, end, market.book, market.deflator)
    return engine


@pytest.fixture(scope="module")
def engine():
    eng = build()
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    with session_scope(engine) as s:
        yield s
        s.rollback()


@pytest.fixture(scope="module")
def history(engine):
    with session_scope(engine) as s:
        yield rf.read_history(s)


# --------------------------------------------------------------------------- reading the ledger


def test_the_cash_flows_of_the_household_are_read_once(session, history):
    hist = history
    assert hist.first == START and hist.last == date(2026, 9, 28)  # the last transaction: the deposit's interest
    assert {f.line for f in hist.flows} <= set(rf.LINES)
    by_label = {}
    for f in hist.flows:
        by_label.setdefault(f.label, []).append(f)
    assert len(by_label["SAMPLE EMPLOYER LTD"]) == 21 and all(f.value > 0 and f.line == "income" for f in by_label["SAMPLE EMPLOYER LTD"])
    assert {f.line for f in by_label["Landlord"]} == {"expenses"} and all(f.value < 0 for f in by_label["Landlord"])
    assert {f.kind for f in by_label["Credit card payment"]} == {"card"} and {f.line for f in by_label["Credit card payment"]} == {"cards"}
    # a share bought is investing, not the spread of the exchange; the loan's installments are marked as such
    assert {f.line for f in by_label["Share purchase"]} == {"investing"}
    assert all(f.kind == "loan" for f in hist.flows if f.label.startswith("Consumer loan"))
    assert "opening" not in {f.line for f in hist.flows} and all(f.on > START for f in hist.flows if f.label == "Salary")
    # the cash the ledger holds, at the prices of the day
    cash = hist.cash_path(date(2026, 6, 30), 5)
    held = sum(
        float(sum(account_balance(session, find_account(session, name), date(2026, 6, 30)).get(code, 0) for code in ("TRY",)))
        for name in ("Checking TRY", "Wallet", "Dad's Checking")
    )
    usd = float(account_balance(session, find_account(session, "USD Account"), date(2026, 6, 30))["USD"])
    assert cash.start == pytest.approx(held + usd * float(hist.price("USD", date(2026, 6, 30))), abs=0.01)
    assert cash.foreign == ["USD"] and cash.left_out == [] and len(cash.path) == 5
    # the cards: every payment and purchase, and no installment purchase or opening balance among the purchases
    [card] = hist.cards.values()
    assert len(card.payments) == 21 and card.purchases and min(a for _, a in card.purchases) > 0
    assert START not in {d for d, _ in card.purchases}
    assert hist.owed(card.account_id, END) == pytest.approx(
        -float(account_balance(session, find_account(session, "Sample Card"), END)["TRY"]), abs=0.01
    )


def test_the_cash_path_is_the_balance_the_ledger_has_day_by_day(session, history):
    origin = date(2026, 3, 10)
    path = history.cash_path(origin, 40)
    rate = float(history.price("USD", origin))
    for k in (1, 9, 25, 40):
        on = origin + timedelta(days=k)
        total = 0.0
        for name in ("Checking TRY", "Wallet", "Dad's Checking", "USD Account"):
            for code, quantity in account_balance(session, find_account(session, name), on).items():
                total += float(quantity) * (rate if code == "USD" else 1.0)
        assert path.path[k - 1] == pytest.approx(total, abs=0.01)
    assert history.cash_path(date(2024, 12, 1), 3).start == 0.0  # before the ledger there is nothing
    assert history.last_on(date(2026, 3, 10)) == date(2026, 3, 10) and history.last_on(date(2024, 1, 1)) is None


# --------------------------------------------------------------------------- the plan


def streams_named(built: rf.Built, label: str):
    return [s for s in built.plan.streams if s.label == label]


def known_named(built: rf.Built, label: str):
    return [k for k in built.known if k.label == label]


def test_the_plan_finds_the_shape_of_the_household(session, history):
    origin = date(2026, 4, 19)
    built = rf.build_plan(session, history, origin, 90)
    assert built.weeks == 52 and built.last_entry == origin and built.start > 0
    # a salary on the 1st that follows prices, a rent on the 3rd, an internet bill that never changes
    salary = known_named(built, "SAMPLE EMPLOYER LTD")
    assert [k.on for k in salary] == [date(2026, 5, 1), date(2026, 6, 1), date(2026, 7, 1)]
    assert all(k.line == "income" and k.amount > 0 and not k.exact for k in salary)
    assert salary[0].amount < salary[1].amount < salary[2].amount  # prices rise
    rent = known_named(built, "Landlord")
    assert [k.on.day for k in rent] == [3, 3, 3] and all(k.line == "expenses" and k.amount < 0 for k in rent)
    internet = known_named(built, "INTERNET PROVIDER")
    assert [k.amount for k in internet] == [-649.0] * 3 and all(k.exact for k in internet)
    assert all(s.follows for s in streams_named(built, "SAMPLE EMPLOYER LTD")) and not any(s.follows for s in streams_named(built, "INTERNET PROVIDER"))
    # the amounts a month brings differ from the usual by the ratios seen; the day does not move in this household
    stream = streams_named(built, "ELECTRICITY COMPANY")[0]
    assert stream.day == 21 and len(stream.ratios) >= 8 and min(stream.ratios) < 0.95 < 1.05 < max(stream.ratios) and set(stream.offsets) == {0}
    # quarterly shares and a gold purchase every other month are recurring too
    assert [k.on for k in known_named(built, "Share purchase")] == [date(2026, 7, 12)]
    assert [k.on for k in known_named(built, "XAU_G savings")] == [date(2026, 6, 5)]
    assert all(k.line == "investing" for k in known_named(built, "Share purchase"))
    # nothing is left to draw from: the household pays everything by card or on a schedule
    assert not any(float(np.abs(p.weeks).sum()) > 1.0 for p in built.plan.pools)
    assert [n.code for n in built.notes] == ["fx"] and str(built.notes[0]) == "USD is held at today's rate."
    assert built.prices.source.startswith("CPI, 12 months to 2026-03") and 0.25 < built.prices.annual < 0.40


def test_the_installments_of_a_loan_are_known_to_the_day(session, history):
    origin = date(2026, 4, 19)
    built = rf.build_plan(session, history, origin, 90)
    loan = known_named(built, "Consumer loan")
    assert [k.on for k in loan] == [date(2026, 4, 20), date(2026, 5, 20), date(2026, 6, 20)]
    assert all(k.exact and k.kind == "loan" and k.line == "loans" for k in loan)
    from financeproject.ledger.loans import all_loans, loan_state

    state = loan_state(session, all_loans(session)[0], origin)
    assert [-k.amount for k in loan] == pytest.approx([float(i.payment) for i in state.remaining[:3]])
    assert [s.day for s in built.plan.streams if s.line == "loans" and s.label == "Consumer loan"] == [1, 31, 62]
    # after the last installment there is none
    later = rf.build_plan(session, history, date(2026, 8, 1), 60)
    assert not known_named(later, "Consumer loan")
    # the plan as of a day before the later installments were paid does not know them paid
    early = rf.build_plan(session, history, date(2026, 2, 10), 45)
    assert [k.on for k in known_named(early, "Consumer loan")] == [date(2026, 2, 20), date(2026, 3, 20)]


def test_a_repayment_ends_when_the_debt_does(session, history):
    """The friend is paid back 1,250 a month until what was borrowed is repaid; the plan stops there."""
    before = rf.build_plan(session, history, date(2026, 3, 25), 60)
    assert [k.on for k in known_named(before, "Paid back to a friend")] == [date(2026, 4, 22)]
    assert known_named(before, "Paid back to a friend")[0].amount == -1250.0
    owed = history.owed(history.flows[[f.label for f in history.flows].index("Paid back to a friend")].account_id, date(2026, 3, 25))
    assert owed == pytest.approx(1250.0, abs=0.01)  # exactly the last part
    after = rf.build_plan(session, history, date(2026, 6, 20), 60)
    assert not known_named(after, "Paid back to a friend")  # it would otherwise go on for ever
    early = rf.build_plan(session, history, date(2026, 1, 25), 90)
    assert [k.amount for k in known_named(early, "Paid back to a friend")] == [-1250.0] * 3


def test_a_card_is_paid_what_was_bought_and_the_installments(session, history):
    origin = date(2026, 5, 9)  # the statement of April has closed: this bill is known to the kuruş
    built = rf.build_plan(session, history, origin, 30)
    [note] = built.cards
    assert note.modeled and (note.cut_day, note.pay_day) == (31, 15) and note.error < 1e-9 and note.payments == 12
    [bill] = [k for k in built.known if k.kind == "card"]
    actual = [a for d, a in next(iter(history.cards.values())).payments if d == date(2026, 5, 15)]
    assert bill.on == date(2026, 5, 15) and not bill.more and bill.exact
    assert -bill.amount == pytest.approx(actual[0], abs=0.01) and bill.parts == pytest.approx(3128.29, abs=0.01)
    # before the statement closes only part of the bill is known
    mid = rf.build_plan(session, history, date(2026, 5, 19), 60)
    june = [k for k in mid.known if k.kind == "card"]
    assert [k.on for k in june] == [date(2026, 6, 15), date(2026, 7, 15)] and june[0].more and not june[0].exact
    assert -june[0].amount < float(next(a for d, a in next(iter(history.cards.values())).payments if d == date(2026, 6, 15)))
    # June's statement closes in 12 days and covers May 1st to 31st, of which 18 days are known; July's covers June
    assert [(b.first, b.last) for b in mid.plan.bills] == [(-18, 12), (13, 42)]
    # the day of the statement is also found with only a few payments, and the opening balance is no purchase
    few = rf.build_plan(session, history, date(2025, 7, 20), 30)
    assert few.cards[0].modeled and few.cards[0].cut_day == 31 and few.cards[0].payments == 6


def test_a_payment_that_is_late_is_expected_at_once_and_one_that_is_very_late_is_not():
    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        for path, kind in (("Assets:Bank:Checking", "checking"),):
            create_account(s, path, kind=kind)
        create_account(s, "Income:Salary")
        create_account(s, "Expenses:Rent")
        create_account(s, "Expenses:Groceries")
        opening_balance(s, "Checking", D(50000), date(2026, 1, 1))
        for m in range(1, 7):
            record_income(s, D(30000), "Income:Salary", "Checking", date(2026, m, 1), "Salary", payee="EMPLOYER")
            record_expense(s, D(9000), "Expenses:Rent", "Checking", date(2026, m, 5), "Rent", payee="Landlord")
            record_expense(s, D(1000 + 100 * m), "Expenses:Groceries", "Checking", date(2026, m, 17), "Market")
        hist = rf.read_history(s)
        # July 1st was a day ago: the salary is awaited tomorrow, not a month from now
        built = rf.build_plan(s, hist, date(2026, 7, 2), 30)
        salary = known_named(built, "EMPLOYER")
        assert [k.on for k in salary] == [date(2026, 7, 3), date(2026, 8, 1)] and not salary[0].late
        late = known_named(rf.build_plan(s, hist, date(2026, 7, 8), 30), "EMPLOYER")
        assert [k.on for k in late] == [date(2026, 7, 9), date(2026, 8, 1)] and late[0].late and not late[1].late
        # more than a third of its period late: it has probably stopped; the rent, 9 days late, is still awaited
        gone = rf.build_plan(s, hist, date(2026, 7, 20), 40)
        assert not known_named(gone, "EMPLOYER") and not known_named(gone, "Landlord")
        near = rf.build_plan(s, hist, date(2026, 7, 14), 20)
        assert [k.on for k in known_named(near, "Landlord")] == [date(2026, 7, 15)] and not known_named(near, "EMPLOYER")
    engine.dispose()


# --------------------------------------------------------------------------- nothing after the origin is looked at


def test_the_plan_knows_nothing_of_what_came_after_its_origin():
    full = build()
    cut = build()
    origin = date(2026, 3, 14)
    with session_scope(full) as a, session_scope(cut) as b:
        history_a = rf.read_history(a)
        for tx in b.query(Transaction).filter(Transaction.date > origin).all():
            b.delete(tx)
        b.flush()
        history_b = rf.read_history(b)
        assert history_b.last == date(2026, 3, 12) and history_a.last == date(2026, 9, 28)
        built_a = rf.build_plan(a, history_a, origin, 75)
        built_b = rf.build_plan(b, history_b, origin, 75)
        assert built_a.start == pytest.approx(built_b.start) and built_a.weeks == built_b.weeks
        assert [(k.on, k.label, round(k.amount, 6), k.kind, k.exact, k.more) for k in built_a.known] == [
            (k.on, k.label, round(k.amount, 6), k.kind, k.exact, k.more) for k in built_b.known
        ]
        assert built_a.plan.streams == built_b.plan.streams and built_a.plan.bills == built_b.plan.bills
        assert built_a.plan.rates == built_b.plan.rates and built_a.plan.lead == built_b.plan.lead
        for pa, pb in zip(built_a.plan.pools + built_a.plan.purchases, built_b.plan.pools + built_b.plan.purchases):
            assert np.array_equal(pa.weeks, pb.weeks)
        fa = rf.forecast(a, origin, 75, draws=300, hist=history_a)
        fb = rf.forecast(b, origin, 75, draws=300, hist=history_b)
        assert all(np.array_equal(fa.paths[k], fb.paths[k]) for k in fa.paths)
    full.dispose()
    cut.dispose()


# --------------------------------------------------------------------------- the forecast


def test_the_forecast_has_a_range_that_widens(session, history):
    origin = date(2026, 4, 19)
    f = rf.forecast(session, origin, 90, hist=history, thresholds=(0.0, 150000.0, 1e9))
    assert len(f.dates) == 90 and f.dates[0] == origin + timedelta(days=1) and f.dates[-1] == origin + timedelta(days=90)
    assert tuple(f.paths) == fc.LEVELS and all(len(p) == 90 for p in f.paths.values())
    stacked = np.array([f.paths[level] for level in fc.LEVELS])
    assert np.all(np.diff(stacked, axis=0) >= -1e-6)
    width = f.paths[0.9] - f.paths[0.1]
    assert width[-1] > width[5] and width[-1] > 5000
    assert f.median[0] == pytest.approx(f.start, rel=0.05) and f.start == pytest.approx(history.cash_path(origin, 1).start)
    # the thresholds: nobody goes under zero, everybody goes under a billion, and some are under 150,000
    assert f.below[0.0] == 0.0 and f.below[1e9] == 1.0 and f.below[0.0] <= f.below[150000.0] <= f.below[1e9]
    assert f.lowest.low <= f.lowest.median <= f.lowest.high and f.lowest.low <= f.start
    # the months partition the horizon, and what flows adds up to the change of the balance
    assert [m.month for m in f.months] == [date(2026, 4, 1), date(2026, 5, 1), date(2026, 6, 1), date(2026, 7, 1)]
    assert f.months[0].first == date(2026, 4, 20) and f.months[-1].last == date(2026, 7, 18)
    assert all(a.last + timedelta(days=1) == b.first for a, b in zip(f.months, f.months[1:]))
    assert sum(m.net for m in f.months) == pytest.approx(sum(f.totals.values()))
    assert all(m.low <= m.closing <= m.high for m in f.months)
    assert f.months[-1].closing == pytest.approx(f.median[-1])
    assert f.months[1].flows["income"] > 90000 and f.months[1].flows["loans"] == pytest.approx(-6112.27 + 1250, abs=1)
    assert f.weeks == 52 and f.draws == 2000 and f.inflation_source.startswith("CPI") and f.last_entry == origin
    assert f.inflation_basis == ("cpi", {"months": 12, "last": "2026-03"}) and f.inflation_source == "CPI, 12 months to 2026-03"
    given = rf.forecast(session, origin, 30, hist=history, inflation=0.4, draws=200)
    assert given.inflation == 0.4 and given.inflation_basis == ("given", {}) and given.inflation_source == "as given"
    # what follows prices grows with the rise asked for, what never changed does not
    still = rf.build_plan(session, history, origin, 90, inflation=0.0)
    steep = rf.build_plan(session, history, origin, 90, inflation=0.8)

    def pay(built):
        return [k.amount for k in known_named(built, "SAMPLE EMPLOYER LTD")]

    assert all(a > b for a, b in zip(pay(steep), pay(still), strict=True)) and pay(steep)[-1] / pay(still)[-1] > 1.1
    assert [k.amount for k in known_named(steep, "INTERNET PROVIDER")] == [-649.0] * 3 == [k.amount for k in known_named(still, "INTERNET PROVIDER")]
    # the same seed, the same forecast; another seed another one, near it
    again = rf.forecast(session, origin, 90, hist=history)
    assert np.array_equal(again.paths[0.5], f.paths[0.5])
    other = rf.forecast(session, origin, 90, hist=history, seed=1)
    assert not np.array_equal(other.paths[0.5], f.paths[0.5]) and abs(other.median[-1] - f.median[-1]) < 0.05 * f.median[-1]


def test_a_known_future_is_near_what_happened(session, history):
    """The household's next ninety days, forecast from April 19th, against the ninety days it then had."""
    origin = date(2026, 4, 19)
    f = rf.forecast(session, origin, 90, hist=history)
    actual = history.cash_path(origin, 90).path
    for k in (7, 14, 30):  # where the calendar decides
        assert abs(actual[k - 1] - f.median[k - 1]) < 0.03 * f.start, k
    for k in (60, 90):  # where the pools of spending do (the card bills of these months were far above those of the year)
        assert abs(actual[k - 1] - f.median[k - 1]) < abs(actual[k - 1] - f.start), k  # nearer than "it stays"
    inside = (actual >= f.paths[0.025]) & (actual <= f.paths[0.975])
    assert inside.mean() > 0.9


def test_the_horizon_and_the_ledger_must_make_sense(session, history):
    with pytest.raises(FinanceError, match="between 1 and 366"):
        rf.forecast(session, date(2026, 4, 19), 0, hist=history)
    with pytest.raises(FinanceError, match="between 1 and 366"):
        rf.forecast(session, date(2026, 4, 19), 400, hist=history)
    with pytest.raises(FinanceError, match="number of draws is between 100 and 10,000"):
        rf.forecast(session, date(2026, 4, 19), 30, hist=history, draws=5)
    with pytest.raises(FinanceError, match="number of draws is between 100 and 10,000"):
        rf.backtest(session, days=30, hist=history, draws=20_000)
    with pytest.raises(FinanceError, match="between -50 % and 1,000 % a year"):
        rf.forecast(session, date(2026, 4, 19), 30, hist=history, inflation=-0.8)
    with pytest.raises(FinanceError, match="between -50 % and 1,000 % a year"):
        rf.build_plan(session, history, date(2026, 4, 19), 30, inflation=12.0)
    with pytest.raises(FinanceError, match="between 1 and 366"):
        rf.backtest(session, days=0, hist=history)
    with pytest.raises(FinanceError, match="step is at least one day"):
        rf.backtest(session, days=30, step=0, hist=history)
    with pytest.raises(FinanceError, match="at least 8 weeks of transactions; the ledger has 3 up to 2025-01-25"):
        rf.build_plan(session, history, date(2025, 1, 25), 30)
    with pytest.raises(FinanceError, match="no transactions up to 2024-06-01"):
        rf.build_plan(session, history, date(2024, 6, 1), 30)
    empty_engine = make_engine(":memory:")
    init_db(empty_engine)
    with session_scope(empty_engine) as s:
        with pytest.raises(FinanceError, match="no transactions up to 2026-01-01"):
            rf.forecast(s, date(2026, 1, 1), 30)
    empty_engine.dispose()


def test_notes_say_what_the_forecast_could_not_use(session, history):
    far = rf.build_plan(session, history, date(2026, 10, 20), 30)  # three weeks and a day after the last transaction
    assert [n.code for n in far.notes] == ["fx", "stale"]
    text = [str(n) for n in far.notes if n.code == "stale"][0]
    assert text.startswith("The last transaction is dated 2026-09-28, 22 days before 2026-10-20")
    young = rf.build_plan(session, history, date(2025, 4, 15), 30)
    assert [n.code for n in young.notes if n.code == "short"] == ["short"] and young.weeks == 14
    assert "14 weeks" in str([n for n in young.notes if n.code == "short"][0])


# --------------------------------------------------------------------------- cards that do not follow a statement


def test_a_card_paid_at_random_is_treated_like_the_other_flows():
    engine = make_engine(":memory:")
    init_db(engine)
    rng = np.random.default_rng(5)
    with session_scope(engine) as s:
        create_account(s, "Assets:Bank:Checking", kind="checking")
        create_account(s, "Liabilities:Card:Random Card", kind="credit_card")
        create_account(s, "Expenses:Shopping")
        create_account(s, "Income:Salary")
        opening_balance(s, "Checking", D(100000), date(2025, 1, 1))
        day = date(2025, 1, 2)
        while day < date(2026, 3, 1):
            if day.day in (3, 9, 14, 21, 27):
                record_expense(s, D(int(rng.integers(200, 2000))), "Expenses:Shopping", "Random Card", day, "Shop", payee="SHOP")
            if day.day == 1:
                record_income(s, D(20000), "Income:Salary", "Checking", day, "Salary", payee="EMPLOYER")
            if day.day in (7, 19, 26) and rng.random() < 0.6:
                record_transfer(s, D(int(rng.integers(500, 7000))), "Checking", "Random Card", day, "Payment")
            day += timedelta(days=1)
        hist = rf.read_history(s)
        built = rf.build_plan(s, hist, date(2026, 3, 1), 60)
        [note] = built.cards
        assert not note.modeled and note.error is not None and note.error > rf.CARD_FIT_LIMIT
        assert [n.code for n in built.notes] == ["no_cpi", "card_poor"] and "Random Card" in str(built.notes[1])
        assert not built.plan.bills and not built.plan.purchases
        assert any(p.line == "cards" and np.any(p.weeks) for p in built.plan.pools)  # its payments are drawn like the rest
        f = rf.forecast(s, date(2026, 3, 1), 60, hist=hist, draws=500)
        assert f.totals["cards"] < 0
    engine.dispose()


def test_a_card_with_few_payments_has_no_statement_day_yet():
    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        create_account(s, "Assets:Bank:Checking", kind="checking")
        create_account(s, "Liabilities:Card:New Card", kind="credit_card")
        create_account(s, "Expenses:Shopping")
        opening_balance(s, "Checking", D(50000), date(2025, 1, 1))
        for m in range(1, 5):
            record_expense(s, D(900 + 10 * m), "Expenses:Shopping", "New Card", date(2025, m, 7), "Shop", payee="SHOP")
            if m > 1:
                record_transfer(s, D(900 + 10 * (m - 1)), "Checking", "New Card", date(2025, m, 15), "Payment")
        built = rf.build_plan(s, rf.read_history(s), date(2025, 4, 20), 30)
        assert [n.code for n in built.notes] == ["short", "no_cpi", "card_few"] and built.cards[0].payments == 3
        assert not built.cards[0].modeled and built.cards[0].cut_day is None and "New Card" in str(built.notes[2])
        assert "fewer than four payments" in str(built.notes[2])
    engine.dispose()


# --------------------------------------------------------------------------- a bill with a season


def test_a_heating_bill_is_forecast_as_the_winter_before_it():
    engine = make_engine(":memory:")
    init_db(engine)
    heat = [3400, 3100, 1500, 700, 300, 250, 240, 250, 300, 800, 1900, 3300]  # a year of gas bills
    with session_scope(engine) as s:
        create_account(s, "Assets:Bank:Checking", kind="checking")
        create_account(s, "Income:Salary")
        create_account(s, "Expenses:Gas")
        opening_balance(s, "Checking", D(200000), date(2024, 1, 1))
        rng = np.random.default_rng(2)
        for year in (2024, 2025):
            for m in range(1, 13):
                if date(year, m, 1) > date(2025, 10, 1):
                    break
                record_income(s, D(40000), "Income:Salary", "Checking", date(year, m, 1), "Salary", payee="EMPLOYER")
                record_expense(
                    s, D(int(heat[m - 1] * rng.uniform(0.92, 1.08))), "Expenses:Gas", "Checking", date(year, m, 12), "GAS", payee="GAS COMPANY"
                )
        hist = rf.read_history(s)
        built = rf.build_plan(s, hist, date(2025, 10, 20), 120)
        gas = known_named(built, "GAS COMPANY")
        assert [k.on for k in gas] == [date(2025, 11, 12), date(2025, 12, 12), date(2026, 1, 12), date(2026, 2, 12)]
        last_year = {(f.on.year, f.on.month): -f.value for f in hist.flows if f.label == "GAS COMPANY"}
        for k in gas:
            assert -k.amount == pytest.approx(last_year[(k.on.year - 1, k.on.month)], rel=0.3)
        assert -gas[2].amount > 4 * 800  # January costs far more than the autumn's usual
        # the ratios are those of one year to the next, not the jumps from one month to the next
        stream = [st for st in built.plan.streams if st.label == "GAS COMPANY"][0]
        assert max(stream.ratios) < 1.3 and min(stream.ratios) > 0.75
        # a bill with no season stays the usual amount
        quiet = rf.build_plan(s, hist, date(2025, 10, 20), 60)
        assert quiet.plan.streams
    engine.dispose()


def test_a_bill_that_steps_up_is_not_drawn_as_a_climb_again():
    """The heating starts in December: the bill goes from hundreds to thousands and stays there."""
    engine = make_engine(":memory:")
    init_db(engine)
    gas = [440, 575, 3772, 3734, 3959, 3772]  # October to March
    with session_scope(engine) as s:
        create_account(s, "Assets:Bank:Checking", kind="checking")
        create_account(s, "Income:Salary")
        create_account(s, "Expenses:Gas")
        opening_balance(s, "Checking", D(200000), date(2025, 9, 1))
        for k, amount in enumerate(gas):
            year, month = 2025 + (9 + k) // 12, (9 + k) % 12 + 1
            record_income(s, D(40000), "Income:Salary", "Checking", date(year, month, 1), "Salary", payee="EMPLOYER")
            record_expense(s, D(amount), "Expenses:Gas", "Checking", date(year, month, 12), "GAS", payee="GAS COMPANY")
        hist = rf.read_history(s)
        for origin, expected in ((date(2026, 3, 20), 3772), (date(2026, 1, 20), 3734)):  # the step seen a month or three on
            stream = streams_named(rf.build_plan(s, hist, origin, 60), "GAS COMPANY")[0]
            # what is expected is the level it is at, not that level made several times larger by the jump it took
            assert -stream.amount == expected and 0.8 < min(stream.ratios) and max(stream.ratios) < 1.3, origin
            assert 0.95 < float(np.mean(stream.ratios)) < 1.1, origin
        # seen with three bills only, a step cannot be told from the noise: the median of three
        early = streams_named(rf.build_plan(s, hist, date(2025, 12, 20), 60), "GAS COMPANY")
        assert [-st.amount for st in early] == [575, 575]
    engine.dispose()


# --------------------------------------------------------------------------- the backtest


def test_a_backtest_scores_the_forecast_against_what_happened(session, history):
    bt = rf.backtest(session, days=60, step=21, draws=300, hist=history, end=date(2026, 9, 30))
    assert bt.days == 60 and bt.step == 21 and len(bt.origins) >= 20
    assert all(b - a == timedelta(days=21) for a, b in zip(bt.origins, bt.origins[1:]))
    assert bt.origins[0] >= START + timedelta(days=rf.MIN_BACKTEST_DAYS) and bt.origins[-1] == date(2026, 7, 30)
    assert [r.horizon for r in bt.rows] == [7, 14, 30, 60, None]
    pooled = bt.rows[-1]
    assert pooled.plan.n == len(bt.origins) * 60 and set(pooled.plan.coverage) == set(rf.INTERVALS)
    assert all(0.0 <= v <= 1.0 for r in bt.rows for v in r.plan.coverage.values())
    # nested intervals: the wider the interval the more often it holds
    c = pooled.plan.coverage
    assert c[0.5] <= c[0.8] <= c[0.9] <= c[0.95]
    # the plan knows the household's calendar: it beats "the balance stays" and the forecast with no structure
    assert pooled.plan.mae < 0.3 * pooled.naive_mae and pooled.baseline is not None
    assert pooled.plan.mae < pooled.baseline.mae and pooled.plan.interval < 0.5 * pooled.baseline.interval
    # and its intervals are not far from what they say, though a little narrow
    assert 0.5 < c[0.8] <= 1.0 and c[0.95] > 0.75
    for r in bt.rows:
        assert r.plan.mae < r.naive_mae


def test_a_backtest_needs_a_past_to_stand_in():
    engine = build(date(2025, 1, 1), date(2025, 5, 31))
    with session_scope(engine) as s:
        with pytest.raises(FinanceError, match="too short for a backtest of 60 days"):
            rf.backtest(s, days=60)
    engine.dispose()


def test_a_backtest_stops_where_the_ledger_does(session, history):
    short = rf.backtest(session, days=30, step=30, draws=200, hist=history, end=date(2026, 3, 31))
    assert short.origins[-1] == date(2026, 3, 1) and [r.horizon for r in short.rows] == [7, 14, 30, None]
