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

import forecast_bench as bench
import numpy as np
import pytest

from financeproject.core import forecast as fc
from financeproject.core.inflation import Deflator
from financeproject.demo import build_demo, synthetic_prices
from financeproject.errors import FinanceError
from financeproject.ledger.accounts import create_account, find_account
from financeproject.ledger.db import init_db, make_engine, session_scope
from financeproject.ledger.installments import record_installment_purchase
from financeproject.ledger.models import Transaction
from financeproject.ledger.queries import account_balance
from financeproject.ledger.transactions import (
    opening_balance,
    record_expense,
    record_income,
    record_transfer,
)
from financeproject.prices.store import load_index, upsert_price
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
    # a salary on the 1st that follows prices (it rises every month here), a rent on the 3rd, an internet bill that never changes
    salary = known_named(built, "SAMPLE EMPLOYER LTD")
    assert [k.on for k in salary] == [date(2026, 5, 1), date(2026, 6, 1), date(2026, 7, 1)]
    assert all(k.line == "income" and k.amount > 0 and not k.exact for k in salary)
    assert salary[0].amount < salary[1].amount < salary[2].amount  # prices rise
    rent = known_named(built, "Landlord")
    assert [k.on.day for k in rent] == [3, 3, 3] and all(k.line == "expenses" and k.amount < 0 for k in rent)
    internet = known_named(built, "INTERNET PROVIDER")
    assert [k.amount for k in internet] == [-649.0] * 3 and all(k.exact for k in internet)
    [salaries], [bill] = streams_named(built, "SAMPLE EMPLOYER LTD"), streams_named(built, "INTERNET PROVIDER")
    assert isinstance(salaries.amounts, fc.Varying) and isinstance(bill.amounts, fc.Fixed) and max(bill.amounts.chances) < 0.03
    # the amounts a month brings differ from the usual by the ratios seen; the day does not move in this household
    [stream] = streams_named(built, "ELECTRICITY COMPANY")
    ratios = stream.amounts.ratios
    assert stream.days[0] == 21 and len(stream.days) == 3 and len(ratios) >= 8 and min(ratios) < 0.95 < 1.05 < max(ratios)
    assert set(stream.offsets) == {0}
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
    [stream] = [s for s in built.plan.streams if s.line == "loans" and s.label == "Consumer loan"]
    assert stream.days == (1, 31, 62) and isinstance(stream.amounts, fc.Exact) and stream.direction == -1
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
    assert [(b.windows[0].first, b.windows[0].last) for b in mid.plan.bills] == [(-18, 12), (13, 42)]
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


# --------------------------------------------------------------------------- made-up ledgers with one thing each


@pytest.fixture
def ledger():
    """An empty ledger with the bundled CPI, a checking account with money in it and a card."""
    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
        create_account(s, "Assets:Bank:Checking", kind="checking")
        create_account(s, "Liabilities:Card:Card", kind="credit_card")
        for path in ("Income:Salary", "Expenses:Rent", "Expenses:Shopping", "Expenses:Water"):
            create_account(s, path)
        opening_balance(s, "Checking", D(500000), date(2024, 12, 31))
        yield s
    engine.dispose()


def test_a_rent_paid_a_day_early_is_not_expected_again_the_next_day(ledger):
    """Due on the 1st, paid on March 31st for April: the plan had a "late" rent on its first day, and May's after it."""
    s = ledger
    for on in (date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1), date(2026, 3, 31)):
        record_expense(s, D(9000), "Expenses:Rent", "Checking", on, "Rent", payee="Landlord")
    built = rf.build_plan(s, rf.read_history(s), date(2026, 4, 3), 60)
    assert [k.on for k in known_named(built, "Landlord")] == [date(2026, 5, 1), date(2026, 6, 1)]
    assert streams_named(built, "Landlord")[0].offsets == (0, 0, 0, -1)


def test_a_salary_keeps_its_amount_until_the_month_of_its_raise(ledger):
    """Raised every January: the plan expects it unchanged to December and raised after it. It used to rise a little
    every month, as a bill does."""
    s = ledger
    for m in range(1, 23):
        on = date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 1)
        record_income(s, D(50000 if on.year == 2025 else 65000), "Income:Salary", "Checking", on, "Salary", payee="EMPLOYER")
    hist = rf.read_history(s)
    built = rf.build_plan(s, hist, date(2026, 10, 10), 120)
    salary = known_named(built, "EMPLOYER")
    assert [k.on.month for k in salary] == [11, 12, 1, 2]
    assert [k.amount for k in salary[:2]] == [65000.0] * 2 and all(k.exact for k in salary[:2])
    assert 65000 * 1.15 < salary[2].amount == salary[3].amount < 65000 * 1.45 and not salary[2].exact  # prices since January
    [stream] = streams_named(built, "EMPLOYER")
    assert stream.amounts.chances[2] == pytest.approx(0.75) and max(stream.amounts.chances[:2]) < 0.1
    # with no raise of its own month in sight the amount stays
    assert all(k.amount == 65000.0 and k.exact for k in known_named(rf.build_plan(s, hist, date(2026, 10, 10), 60), "EMPLOYER"))


def test_two_bills_of_one_month_are_both_its_bill(ledger):
    """A bill compared with the year before: the amounts of a month with two payments are added, not overwritten."""
    s = ledger
    winter = {12: 900, 1: 1000, 2: 950, 3: 700}
    for m in range(1, 22):
        on = date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 10)
        amount = winter.get(on.month, 200) + on.month
        if on == date(2026, 1, 10):  # paid in two parts
            record_expense(s, D(amount - 400), "Expenses:Water", "Checking", on, "Water", payee="WATERWORKS")
            record_expense(s, D(400), "Expenses:Water", "Checking", on + timedelta(days=3), "Water", payee="WATERWORKS")
        else:
            record_expense(s, D(amount), "Expenses:Water", "Checking", on, "Water", payee="WATERWORKS")
    hist = rf.read_history(s)
    built = rf.build_plan(s, hist, date(2026, 9, 20), 130)
    [stream] = streams_named(built, "WATERWORKS")
    assert isinstance(stream.amounts, fc.Seasonal) and [k.on.month for k in known_named(built, "WATERWORKS")] == [10, 11, 12, 1]
    january = rf.Prices(hist.index, date(2026, 9, 20)).real(1001.0, date(2026, 1, 10))
    assert stream.amounts.before[3] == pytest.approx(january, rel=0.01)


def test_installment_purchases_still_to_be_made_are_in_the_card_bills(ledger):
    """A purchase in three parts every month: the bills to come hold the parts of the purchases of the coming months as
    well. Only the purchases already made used to be there, so that the cash looked better the further away."""
    s = ledger
    for m in range(1, 16):
        month = date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 1)
        record_expense(s, D(1000), "Expenses:Shopping", "Card", month.replace(day=6), "Market", payee="MARKET")
        record_expense(s, D(400 + 20 * m), "Expenses:Shopping", "Card", month.replace(day=25), "Market", payee="MARKET")
        record_installment_purchase(s, D(3000), "Expenses:Shopping", "Card", month.replace(day=12), "Shoes", 3)
        # the statement of the 20th is paid on the 5th: what was bought from the 21st on and the parts due this month
        if m > 1:
            bill = 1000 + (400 + 20 * (m - 2)) * (m > 2) + 1000 * min(m - 1, 3)
            record_transfer(s, D(bill), "Checking", "Card", month.replace(day=5), "Card payment")
    origin = date(2026, 3, 8)
    hist = rf.read_history(s)
    built = rf.build_plan(s, hist, origin, 120, inflation=0.0)
    assert built.cards[0].modeled and built.cards[0].error < 1e-9 and built.cards[0].cut_day == 24
    [card] = hist.cards.values()
    pool = f"card:{card.account_id}"
    assert {p.name for p in built.plan.purchases} == {pool, f"{pool}+1", f"{pool}+2", f"{pool}+3"}
    april, may, june, july = built.plan.bills
    # April's bill: the parts of purchases made by now are known, and of those to come one bought in March is in it
    assert april.windows == (fc.Window(pool, -11, 16), fc.Window(f"{pool}+1", -7, 23))
    assert {w.pool: (w.first, w.last) for w in june.windows if w.pool != pool} == {
        f"{pool}+1": (54, 84), f"{pool}+2": (24, 53), f"{pool}+3": (-7, 23),
    }
    assert [b.parts for b in (april, may, june, july)] == [2000.0, 1000.0, 0.0, 0.0]  # January's and February's purchases
    # July's bill is a month of market and three parts of 1,000, as any month's is, in the prices of the origin
    late = -fc.simulate(built.plan, 4000).line_total("cards", 100, 120).mean()
    prices = rf.Prices(hist.index, origin, 0.0)
    market = sum(prices.real(a, d) for d, a in card.purchases[-24:]) / 12
    shoes = 3000 * float(np.mean([prices.real(1.0, d) for d, _ in card.purchases[-24:]]))
    assert late == pytest.approx(market + shoes, rel=0.1)
    # a statement that has closed is known, also in the last days of a month whose purchases are billed in the next one
    closed = [k for k in rf.build_plan(s, hist, date(2026, 2, 25), 60).known if k.kind == "card"]
    assert [(k.on.month, k.exact, k.more) for k in closed] == [(3, True, False), (4, False, True)]


def test_what_past_payments_were_over_their_statements_is_drawn(ledger):
    """A yearly fee the statement does not explain: the bills to come have it now and then."""
    s = ledger
    for m in range(1, 15):
        month = date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 1)
        record_expense(s, D(2000 + 10 * m), "Expenses:Shopping", "Card", month.replace(day=10), "Market", payee="MARKET")
        if m > 1:
            fee = 600 if m == 7 else 0
            record_transfer(s, D(2000 + 10 * (m - 1) + fee), "Checking", "Card", month.replace(day=5), "Card payment")
    built = rf.build_plan(s, rf.read_history(s), date(2026, 2, 20), 30)
    misses = built.plan.bills[0].misses
    assert built.cards[0].modeled and 0 < built.cards[0].error < 0.05 and len(misses) == 12
    assert sum(abs(x) > 1e-6 for x in misses) == 1 and max(misses) > 600


def test_the_price_index_of_a_month_is_not_known_before_it_is_published(ledger):
    """Standing on April 2nd the index of March is not out: a backtest that used it would know the future."""
    index = load_index(ledger)

    def last(on):
        return rf.Prices(index, on).deflator.last_month

    assert last(date(2026, 4, 2)) == last(date(2026, 4, 4)) == date(2026, 2, 1) and last(date(2026, 4, 5)) == date(2026, 3, 1)
    prices = rf.Prices(index, date(2026, 4, 2))
    assert prices.basis == ("cpi", {"months": 12, "last": "2026-02"}) and 40 < prices.lead < 50
    assert prices.level(date(2026, 2, 14)) == pytest.approx(1.0, abs=0.01) and prices.level(date(2025, 2, 14)) < 0.8


def test_what_was_paid_after_the_last_index_is_not_put_up_for_prices_twice(ledger):
    """The index of August is the last one known on 4 October. A bill paid on 1 October has the prices of 1 October in it
    already: a month later it has risen by a month, not by the two and a half since the middle of August."""
    s = ledger
    index = load_index(s)
    origin = date(2026, 10, 4)
    prices = rf.Prices(index, origin)
    assert prices.basis[1]["last"] == "2026-08"
    paid = {}
    for m in range(1, 11):  # a bill that follows prices to the kuruş, as far as they are known, and as expected after
        on = date(2026, m, 1)
        paid[on] = 1000 * prices.level(on)
        record_expense(s, D(f"{paid[on]:.2f}"), "Expenses:Water", "Checking", on, "Water", payee="WATERWORKS")
    built = rf.build_plan(s, rf.read_history(s), origin, 30)
    [bill] = known_named(built, "WATERWORKS")
    assert bill.on == date(2026, 11, 1) and not bill.exact
    month = float(fc.growth((bill.on - date(2026, 10, 1)).days, prices.monthly))
    assert -bill.amount == pytest.approx(paid[date(2026, 10, 1)] * month, rel=1e-4) and 1.01 < month < 1.04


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
        [amounts] = [st.amounts for st in built.plan.streams if st.label == "GAS COMPANY"]
        assert isinstance(amounts, fc.Seasonal) and max(amounts.ratios) < 1.3 and min(amounts.ratios) > 0.75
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
            [stream] = streams_named(rf.build_plan(s, hist, origin, 60), "GAS COMPANY")
            ratios = stream.amounts.ratios
            # what is expected is the level it is at, not that level made 6.5 times larger by the jump it took
            assert stream.amounts.usual == expected and 0.8 < min(ratios) and max(ratios) < 1.4, origin
            assert 0.95 < float(np.mean(ratios)) < 1.1, origin
        # seen with three bills only, a step cannot be told from the noise: the median of three
        [early] = streams_named(rf.build_plan(s, hist, date(2025, 12, 20), 60), "GAS COMPANY")
        assert early.amounts.usual == 575 and len(early.days) == 2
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


def test_the_ranges_hold_what_happens_as_often_as_they_say():
    """Households of many kinds (tests/forecast_bench.py; docs/METHOD.md has the table of many more): the real balance
    of 30, 60 and 90 days later is inside the 80 % range about 80 % of the time. When every bill was drawn on its own,
    raises were unknown and the average of the past was taken for the true one, it was 70 % here."""
    index = bench.bundled_index()
    deflator = Deflator(index)
    homes = [bench.household(seed, deflator) for seed in range(20)]
    tally = bench.run(homes, index, origins=4, draws=400)
    held = {share: np.mean([tally.coverage(h, share) for h in (30, 60, 90)]) for share in rf.INTERVALS}
    assert 0.45 < held[0.5] < 0.62 and 0.75 < held[0.8] < 0.90 and 0.88 < held[0.95] <= 0.98
    assert abs(np.mean(tally.under[90]) - np.mean(tally.over[90])) < 0.08  # it leans to neither side
    assert np.mean(tally.score[90]) < 2.5
