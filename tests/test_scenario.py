"""Scenarios (08) on a made-up household: the markets shipped with the package, the household on the origin, what if,
the past crises and what matters most."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pytest
from test_forecast import build

from financeproject.core import forecast as fc
from financeproject.core import scenario as sc
from financeproject.core.dates import add_months, month_start
from financeproject.core.loans import LoanTerms, schedule
from financeproject.errors import FinanceError
from financeproject.ledger.db import session_scope
from financeproject.prices.store import CPI, load_index, upsert_index, upsert_price
from financeproject.reports import forecast as rf
from financeproject.reports import scenario as rs
from financeproject.reports.balance_sheet import build_balance_sheet

ORIGIN = date(2026, 9, 30)
E = rs.Event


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


@pytest.fixture(scope="module")
def setup(engine, history):
    with session_scope(engine) as s:
        yield rs.prepare(s, ORIGIN, 24, hist=history)


def zero(setup: rs.Setup, rows: int = 1) -> np.ndarray:
    return np.zeros((rows, len(setup.grid.months), 5))


def expected(setup: rs.Setup, *events: rs.Event) -> rs.Run:
    return rs.run_expected(setup, rs.apply(setup, events), zero(setup))


# --------------------------------------------------------------------------- the markets


def test_the_history_is_every_month_the_ledger_knows_all_of(session, history):
    h = rs.market_history(session, history)
    assert h.months[0] == date(2005, 2, 1) and h.months[-1] == date(2026, 9, 1)  # the CPI shipped ends there
    k = h.index(date(2018, 8, 1))
    assert h.values[k, sc.USD] == pytest.approx(0.290, abs=0.001) and h.values[k, sc.RATE] == 0.1775
    # newer months: the CPI and the month-end prices the ledger stores extend it
    cpi = load_index(session)
    for m in (date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)):
        upsert_index(session, CPI, m, Decimal(str(cpi[date(2026, 9, 1)] * 1.02 ** (m.month - 9))), "evds")
    for on, usd, eur, gram in ((date(2026, 12, 31), "52", "58", "120"),):
        upsert_price(session, "USD", "TRY", on, Decimal(usd), "tcmb")
        upsert_price(session, "EUR", "TRY", on, Decimal(eur), "tcmb")
        upsert_price(session, "XAU_G", "USD", on, Decimal(gram), "frankfurter")
    longer = rs.market_history(session, rf.read_history(session))
    assert longer.months[-1] == date(2026, 12, 1)
    assert np.exp(longer.values[-1, sc.USD]) == pytest.approx(52 / 50.7195)
    assert np.exp(longer.values[-1, sc.GOLD]) == pytest.approx(120 * 31.1034768 / 3659.79)


# --------------------------------------------------------------------------- the household on the origin


@pytest.mark.parametrize("origin", [date(2026, 9, 30), date(2026, 3, 14), date(2025, 9, 1)])
def test_the_household_starts_where_the_balance_sheet_and_the_cash_are(session, history, origin):
    setup = rs.prepare(session, origin, 12, hist=history)
    house = setup.household
    assert house.worth == pytest.approx(float(build_balance_sheet(session, origin).net_worth.net.try_), abs=0.01)
    liquid = house.cash + sum(h.value for h in house.holdings if h.liquid)
    assert liquid == pytest.approx(history.cash_path(origin, 1).start, abs=0.01)
    moves = {h.label: h.moves for h in house.holdings}
    assert moves["Assets:FX:USD Account"] == "USD" and moves["Assets:Gold:Gram Gold"] == "gold"
    assert moves["Assets:Bank:Time Deposit TRY"] == "rate" and moves["Assets:Investments:Demo Fund"] == "real"
    assert moves["Liabilities:Credit Card:Sample Card"] == "real"
    assert {n.code for n in setup.notes} >= {"kept_real", "deposit_interest"}
    assert setup.history.months[-1] <= add_months(month_start(origin), -1)  # only what was known on the origin


def test_a_loan_and_a_debt_to_a_friend_fall_as_they_are_paid(session, history):
    setup = rs.prepare(session, date(2026, 3, 14), 12, hist=history)
    loans = {loan.label: loan for loan in setup.household.loans}
    plan = loans["Consumer loan"]
    assert plan.owed == pytest.approx(21715, abs=1) and plan.left[-1] == 0.0 and list(plan.left) == sorted(plan.left, reverse=True)
    friend = loans["Liabilities:Personal:Borrowed from a Friend"]
    assert friend.owed == 2500 and friend.left[:3] == (1250.0, 0.0, 0.0)


def test_the_plan_goes_on_for_as_many_months_as_asked(setup):
    plan = setup.plan
    assert plan.days == setup.grid.days == (date(2028, 9, 30) - ORIGIN).days
    salary = next(s for s in plan.streams if s.label == "SAMPLE EMPLOYER LTD")
    assert len(salary.days) == 24 and salary.days[-1] <= plan.days
    gas = next(s for s in plan.streams if isinstance(s.amounts, fc.Seasonal))
    # the bill of a month more than a year ahead starts from the same month of the last year seen
    assert gas.amounts.before[:12] == gas.amounts.before[12:24]
    assert len([b for b in plan.bills if b.label == "Sample Card"]) == 24


# --------------------------------------------------------------------------- what if


def test_a_scenario_is_the_same_for_the_same_seed_and_its_ranges_are_in_order(session, history):
    one = rs.scenario(session, ORIGIN, 12, draws=200, seed=4, hist=history)
    two = rs.scenario(session, ORIGIN, 12, draws=200, seed=4, hist=history)
    assert one.outcome.end_worth == two.outcome.end_worth and one.baseline is None
    o = one.outcome
    assert len(o.months) == 13 and o.months[0].month == date(2026, 9, 1) and o.months[-1].end == date(2027, 9, 30)
    assert o.months[0].worth[0.5] == pytest.approx(o.start_worth) and o.months[0].cash[0.5] == pytest.approx(o.start_cash)
    for m in o.months:
        assert list(m.worth.values()) == sorted(m.worth.values()) and list(m.cash.values()) == sorted(m.cash.values())
    assert o.end_worth[0.1] < one.central.end_worth[0.5] < o.end_worth[0.9]
    assert 0.0 <= o.below <= 1.0 and o.draws == 200
    three = rs.scenario(session, ORIGIN, 12, draws=200, seed=5, hist=history)
    assert three.outcome.end_worth != o.end_worth


def test_the_dollar_jumping_raises_what_follows_it_and_nothing_else(setup):
    base = expected(setup)
    jump = expected(setup, E("lira", date(2026, 11, 1), 0.3))
    k = 2  # the end of November, the second month after the origin's
    usd_gold = sum(h.value for h in setup.household.holdings if h.moves in ("USD", "EUR", "gold"))
    assert usd_gold > 0
    assert np.allclose(jump.projection.worth[:, :k], base.projection.worth[:, :k])
    paths = sc.make_paths(setup.grid, setup.central, zero(setup))
    ratios = {"USD": paths.fx("USD")[0], "gold": paths.gold()[0]}
    gain = sum(h.value * ratios[h.moves] for h in setup.household.holdings if h.moves in ratios) * 0.3
    assert jump.projection.worth[0, k:] - base.projection.worth[0, k:] == pytest.approx(gain[k:], rel=1e-9)
    assert jump.projection.cash[0, -1] - base.projection.cash[0, -1] == pytest.approx(
        0.3 * sum(h.value for h in setup.household.holdings if h.liquid and h.moves == "USD") * ratios["USD"][-1]
    )


def test_income_that_stops_comes_back_when_its_months_are_over(setup):
    base = expected(setup)
    stop = expected(setup, E("stop", date(2026, 11, 1), count=3))
    income = stop.projection.flows["income"][0]
    assert not income[2:5].any() and income[5] == pytest.approx(base.projection.flows["income"][0, 5])
    assert income[1] == pytest.approx(base.projection.flows["income"][0, 1])
    lost = base.projection.flows["income"][0, 2:5].sum()
    gone = base.projection.cash[0, 4] - stop.projection.cash[0, 4]
    interest = base.projection.flows["interest"][0, :5].sum() - stop.projection.flows["interest"][0, :5].sum()
    assert gone == pytest.approx(lost + interest) and 0 < interest < 0.1 * lost  # and what it would have earned
    one = expected(setup, E("stop", date(2026, 11, 1), count=0, label="SAMPLE EMPLOYER LTD"))
    assert not one.projection.flows["income"][0, 2:].any()  # the household's only income, for good


def test_a_loan_brings_cash_now_and_costs_its_interest(setup):
    base = expected(setup)
    loan = expected(setup, E("loan", date(2026, 11, 2), 120000, count=12, rate=0.03))
    flows = loan.projection.flows["loans"][0] - base.projection.flows.get("loans", np.zeros((1, 25)))[0]
    assert flows[2] == pytest.approx(120000.0) and flows[3] < 0  # paid out in November, the first installment in December
    terms = LoanTerms(Decimal(120000), Decimal("0.03"), 12, date(2026, 12, 2), kkdf=Decimal("0.15"), bsmv=Decimal("0.15"))
    assert -flows[3:15].sum() == pytest.approx(float(sum(i.payment for i in schedule(terms))))
    worth = loan.projection.worth[0] - base.projection.worth[0]
    assert 0 < worth[2] < 0.04 * 120000  # borrowed and held: what it earns, its interest not due before the installment
    assert worth[-1] < 0  # the interest and its taxes are more than the cash earns


def test_buying_something_that_keeps_its_value_costs_less_than_spending_as_much(setup):
    base = expected(setup)
    keep = expected(setup, E("payment", date(2027, 1, 1), 300000, keep=True))
    spend = expected(setup, E("payment", date(2027, 1, 1), 300000))
    k = 4  # January 2027
    paid = base.projection.cash[0, k] - spend.projection.cash[0, k]
    assert paid == pytest.approx(300000 * spend.projection.prices[0, k], rel=0.03)  # today's prices, risen
    assert -0.04 * 300000 < keep.projection.worth[0, k] - base.projection.worth[0, k] < 0  # but what the cash earned
    assert base.projection.worth[0, k] - spend.projection.worth[0, k] == pytest.approx(paid, rel=0.01)
    assert keep.projection.real_worth[0, -1] > spend.projection.real_worth[0, -1] + 250000


def test_spending_raises_and_the_rate_change_what_they_should(setup):
    base = expected(setup)
    more = expected(setup, E("spending", date(2026, 10, 1), 0.2))
    assert (more.projection.flows["cards"][0, 2:] < base.projection.flows["cards"][0, 2:]).all()
    internet = next(s for s in setup.plan.streams if s.label == "INTERNET PROVIDER")
    raised = rs.apply(setup, (E("raise", date(2027, 3, 1), 0.5, label="INTERNET PROVIDER"),))
    new = next(s for s in raised.plan.streams if s.label == "INTERNET PROVIDER")
    rises = [1.0] * len(internet.days)
    before, after = internet.expected(rises), new.expected(rises)
    j = next(j for j, d in enumerate(internet.days) if ORIGIN + timedelta(days=d) >= date(2027, 3, 1))
    assert after[j] == pytest.approx(before[j - 1] * 1.5) and after[:j] == pytest.approx(before[:j])
    rate = rs.apply(setup, (E("rate", date(2027, 1, 1), 0.2),))
    p = sc.make_paths(setup.grid, rate.central, zero(setup), shocks=rate.shocks)
    assert p.rate[0, setup.grid.months.index(date(2026, 12, 1))] == setup.rate
    assert p.rate[0, setup.grid.months.index(date(2027, 1, 1)) :] == pytest.approx(0.2)
    hot = rs.apply(setup, (E("inflation", None, 0.6),))
    assert np.exp(12 * hot.central.cpi) == pytest.approx(1.6)


def test_what_if_options_that_cannot_be_are_refused(setup):
    for event, text in (
        (E("lira", date(2030, 1, 1), 0.1), "not in the scenario's months"),
        (E("lira", date(2026, 8, 1), 0.1), "not in the scenario's months"),
        (E("raise", date(2027, 1, 1), 0.1, label="NOBODY"), "No amount 'NOBODY'"),
    ):
        with pytest.raises(FinanceError, match=text):
            rs.apply(setup, (event,))
    for kwargs, text in (
        ({"kind": "loan", "value": 1000}, "A loan needs"),
        ({"kind": "spending", "value": -1.5}, "more than all of it"),
        ({"kind": "inflation", "value": 20}, "between -50 % and 1,000 %"),
        ({"kind": "wish"}, "Unknown event"),
    ):
        with pytest.raises(FinanceError, match=text):
            E(**kwargs)


def test_the_horizon_and_the_draws_are_bounded(session, history):
    with pytest.raises(FinanceError, match="between 1 and 60 months"):
        rs.prepare(session, ORIGIN, 61, hist=history)
    with pytest.raises(FinanceError, match="between 100 and 5,000"):
        rs.scenario(session, ORIGIN, 12, draws=50, hist=history)


# --------------------------------------------------------------------------- past crises and what matters most


def test_every_past_crisis_is_replayed_from_next_month(session, history):
    r = rs.stress(session, ORIGIN, 24, hist=history)
    assert [e.key for e in r.episodes] == [key for _, key in rs.EPISODES]
    assert all(e.known == 24 for e in r.episodes)  # the latest, June 2023, has its two years in the history
    crisis = {e.key: e for e in r.episodes}
    assert crisis["episode_2021"].dollar > 2 * r.central.dollar and crisis["episode_2021"].prices > r.central.prices
    assert r.central.end_worth == pytest.approx(rs.summarize(r.setup, expected(r.setup)).end_worth[0.5])
    assert len(r.starts) == len(r.setup.history) - sc.TREND - 24 + 1 == len(r.every_worth)
    assert r.starts[0] == date(2006, 2, 1)
    short = rs.stress(session, ORIGIN, 60, hist=history)
    assert {e.key: e.known for e in short.episodes}["episode_2023"] == len(r.setup.history) - r.setup.history.index(date(2023, 6, 1))


def test_what_matters_most_adds_up(session, history):
    r = rs.sensitivity(session, ORIGIN, 24, samples=256, hist=history)
    worth = r.indices["worth"]
    assert worth.names == rs.FACTORS and worth.n == 256
    assert np.all(worth.total >= -0.02) and np.all(worth.first <= worth.total + 0.05)
    assert 0.8 < worth.first.sum() <= 1.05  # nearly additive: little is left to the assumptions together
    lira = rs.FACTORS.index("lira")
    assert worth.total[lira] > 0.2  # the household holds dollars and gold
    lo, hi = r.ranges["inflation"]
    assert lo < 0 < hi and r.ranges["raises"] == (0.05, 0.95)
    # an outcome whose spread is under 1 % of the net worth has no shares worth showing
    assert r.runs == 256 * 8 and not r.steady("worth") and worth.std > 0.01 * r.setup.household.worth
    lowest = r.indices["lowest"]
    assert r.steady("lowest") == (lowest.std < 0.01 * max(abs(lowest.mean), r.setup.household.worth))
