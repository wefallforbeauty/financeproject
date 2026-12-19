"""Cash-flow forecasting (06), the mathematics: weeks drawn again in blocks, the simulation, the scores, the statement
day of a card.

The simulation is checked where the answer is known (constant weeks, exact flows, pools drawn together) and by the one
property that makes an interval worth having: against a past drawn from a known process, the 80 % interval holds the
future about 80 % of the time. The statement day is recovered from cards made with a known one.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from financeproject.core import forecast as fc
from financeproject.core.dates import days_in_month

ORIGIN = date(2026, 6, 30)


# --------------------------------------------------------------------------- prices


def test_prices_grow_at_a_monthly_rate():
    assert fc.growth(0, 0.03) == pytest.approx(1.0)
    assert fc.growth(fc.DAYS_IN_MONTH, 0.03) == pytest.approx(1.03)
    assert fc.growth([0, 30.4375, 60.875], 0.02) == pytest.approx([1.0, 1.02, 1.02**2])
    assert fc.growth(np.arange(10), 0.0) == pytest.approx(np.ones(10))
    assert np.all(np.diff(fc.growth(np.arange(100), 0.01)) > 0)
    assert fc.rate_between(100, 130, 6) == pytest.approx(1.3 ** (1 / 6) - 1)
    assert fc.growth(6 * fc.DAYS_IN_MONTH, fc.rate_between(100, 130, 6)) == pytest.approx(1.3)
    assert fc.rate_between(100, 100, 3) == 0.0 and fc.rate_between(0, 100, 3) == 0.0 and fc.rate_between(100, 130, 0) == 0.0


def test_a_month_of_inflation_is_drawn_from_the_months_seen():
    rng = np.random.default_rng(3)
    one = fc.price_levels((0.02,), 70, 4, rng)
    assert one.shape == (4, 70) and np.allclose(one, fc.growth(np.arange(1, 71), 0.02))  # a single rate: a smooth path
    seen = (0.01, 0.02, 0.04)
    levels = fc.price_levels(seen, 100, 4000, rng)
    assert levels.shape == (4000, 100) and np.all(levels >= 1.0) and np.all(np.diff(levels, axis=1) > 0)
    # the paths stay between those of the smallest and the largest rate, and widen as the months go
    days = np.arange(1, 101)
    assert np.all(levels >= fc.growth(days, 0.01) - 1e-12) and np.all(levels <= fc.growth(days, 0.04) + 1e-12)
    spread = levels.std(axis=0)
    assert spread[99] > spread[40] > spread[5] > 0
    # within the first month prices move at that month's rate: one of the three, each a third of the time
    first = levels[:, 29] ** (fc.DAYS_IN_MONTH / 30)
    assert set(np.round(first, 9)) == {1.01, 1.02, 1.04}
    assert all(abs(np.mean(np.isclose(first, v)) - 1 / 3) < 0.03 for v in (1.01, 1.02, 1.04))


# --------------------------------------------------------------------------- the weeks of the past


def test_weeks_end_on_the_origin():
    items = [
        (ORIGIN, 1.0),  # the last day: the last week
        (ORIGIN - timedelta(days=6), 2.0),  # the first day of the last week
        (ORIGIN - timedelta(days=7), 4.0),  # the last day of the week before
        (ORIGIN - timedelta(days=13), 8.0),
        (ORIGIN - timedelta(days=14), 16.0),
        (ORIGIN - timedelta(days=20), 32.0),  # the oldest of three weeks
        (ORIGIN - timedelta(days=21), 64.0),  # too old
        (ORIGIN + timedelta(days=1), 128.0),  # in the future
    ]
    assert list(fc.week_sums(items, ORIGIN, 3)) == [48.0, 12.0, 3.0]
    assert list(fc.week_sums(items, ORIGIN, 4)) == [64.0, 48.0, 12.0, 3.0]
    assert list(fc.week_sums([], ORIGIN, 2)) == [0.0, 0.0]


def test_blocks_of_consecutive_weeks_wrap_round():
    rng = np.random.default_rng(1)
    for n, length, block in ((10, 13, 4), (52, 26, 4), (5, 40, 3), (3, 7, 1), (6, 6, 9)):
        index = fc.block_indices(n, length, block, 50, rng)
        assert index.shape == (50, length) and index.min() >= 0 and index.max() < n
        b = max(1, min(block, n))
        for row in index:
            for k in range(0, length - 1):
                if (k + 1) % b:  # inside a block the next week follows
                    assert row[k + 1] == (row[k] + 1) % n
    a = fc.block_indices(20, 9, 4, 5, np.random.default_rng(7))
    assert np.array_equal(a, fc.block_indices(20, 9, 4, 5, np.random.default_rng(7)))
    # every start is possible, the wrap included
    starts = fc.block_indices(6, 4, 4, 2000, np.random.default_rng(3))[:, 0]
    assert set(starts) == set(range(6))
    assert [fc.block_length(n) for n in (1, 2, 3, 6, 11, 12, 52)] == [1, 1, 1, 2, 3, 4, 4]


def test_the_ratios_of_amounts_to_the_usual_one():
    assert fc.amount_ratios([100, 110, 99]) == pytest.approx((1.1, 99 / 105))
    assert fc.amount_ratios([100]) == () and fc.amount_ratios([]) == ()
    assert fc.amount_ratios([100, 0]) == ()  # a zero is no amount
    # the base is the median of the three before
    assert fc.amount_ratios([10, 20, 30, 45, 40])[2:] == pytest.approx((45 / 20, 40 / 30))
    # robust: a climb is not drawn again, and a step is not noise
    usual = (1.1 * 99 / 105) ** 0.5  # the middle of two ratios, on the logarithms
    assert fc.amount_ratios([100, 110, 99], robust=True) == pytest.approx((1.1 / usual, 99 / 105 / usual))
    assert fc.amount_ratios([100], robust=True) == () and fc.amount_ratios([100, 120], robust=True) == (1.0,)
    heating = [440, 575, 3772, 3734, 3959, 3772]  # a bill that steps up when the heating starts
    raw = fc.amount_ratios(heating)
    assert raw == pytest.approx((575 / 440, 3772 / 507.5, 3734 / 575, 3959 / 3734, 1.0))  # two of 6.5 and 7.4
    kept = fc.amount_ratios(heating, robust=True)
    assert len(kept) == 3 and float(np.median(kept)) == pytest.approx(1.0) and 0.9 < min(kept) < 1.0 < max(kept) < 1.3
    # calm ratios are all kept, however much they differ, if none is far from the rest
    calm = fc.amount_ratios([100, 90, 120, 105, 80, 110, 95, 130], robust=True)
    assert len(calm) == 7 and float(np.median(calm)) == pytest.approx(1.0)
    assert fc.amount_ratios([100, 100, 100, 100, 160], robust=True) == pytest.approx((1.0, 1.0, 1.0, 1.6))  # not far enough


def test_the_next_amount_of_a_bill_that_varies():
    assert fc.next_amount([]) == (0.0, (1.0,))
    assert fc.next_amount([100.0]) == (100.0, (1.0,))  # nothing to tell the ratios from
    # noise around a level: the median of three is steadier than the last one
    typical, ratios = fc.next_amount([100, 120, 90, 110, 95, 105, 100])
    assert typical == 100 and len(ratios) == 6
    # a step: the last amount has caught up with it, and the step is not drawn again
    typical, ratios = fc.next_amount([100, 100, 100, 100, 100, 400, 400, 400, 400])
    assert typical == 400 and ratios == (1.0,) * 7
    # the same step seen too early to tell (three amounts or fewer) is read as the median of three
    assert fc.next_amount([100, 100, 400])[0] == 100
    # a ratio is always something to draw, even if every amount is the same
    assert fc.next_amount([50, 50, 50, 50]) == (50.0, (1.0, 1.0, 1.0))


def monthly_amounts(pattern, years, noise, seed, first_year=2024):
    rng = np.random.default_rng(seed)
    return {
        (first_year + k // 12, k % 12 + 1): pattern[k % 12] * rng.uniform(1 - noise, 1 + noise) for k in range(12 * years)
    }


def test_a_bill_with_a_season_is_told_from_one_without():
    winter = [3400, 3100, 1500, 700, 300, 250, 240, 250, 300, 800, 1900, 3300]
    heating = monthly_amounts(winter, 2, 0.08, 1)
    ratios = fc.seasonal_ratios(heating)
    assert ratios is not None and len(ratios) == 12 and all(0.8 < r < 1.25 for r in ratios)
    quiet = monthly_amounts([1200] * 12, 3, 0.12, 2)
    assert fc.seasonal_ratios(quiet) is None  # noise is no season: a year ago is no better than the usual
    # a bill that merely drifts up is not seasonal either
    drift = {(2024 + k // 12, k % 12 + 1): 1000 * 1.03**k for k in range(30)}
    assert fc.seasonal_ratios(drift) is None
    # a year of bills has nothing a year before it, and a year and a few months not enough of them
    assert fc.seasonal_ratios(monthly_amounts(winter, 1, 0.05, 3)) is None
    first = {k: v for k, v in heating.items() if k <= (2025, 4)}
    assert len(first) == 16 and fc.seasonal_ratios(first) is None  # four months to compare
    assert fc.seasonal_ratios({k: v for k, v in heating.items() if k <= (2025, 6)}) is not None  # six
    assert fc.seasonal_ratios({}) is None


# --------------------------------------------------------------------------- the calendar


def test_dates_on_a_day_of_the_month():
    assert fc.on_day(date(2027, 2, 9), 31) == date(2027, 2, 28)
    assert fc.on_day(date(2028, 2, 9), 31) == date(2028, 2, 29)
    assert fc.on_day(date(2026, 4, 30), 15) == date(2026, 4, 15)
    assert fc.monthly_dates(31, date(2026, 12, 19), date(2027, 4, 30)) == [
        date(2026, 12, 31), date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)
    ]
    assert fc.monthly_dates(15, date(2026, 12, 15), date(2027, 2, 15)) == [date(2027, 1, 15), date(2027, 2, 15)]
    assert fc.monthly_dates(15, date(2026, 12, 16), date(2027, 1, 14)) == []
    assert fc.usual_day([date(2026, 1, 3), date(2026, 2, 5), date(2026, 3, 4), date(2026, 4, 4)]) == 4
    assert fc.usual_day([date(2026, 1, 30), date(2026, 2, 28)]) == 29
    # early or late by a few days, also across the end of a month
    dates = [date(2026, 3, 30), date(2026, 5, 2), date(2026, 5, 27), date(2026, 3, 1)]
    assert fc.offsets_from(dates, 30) == (0, 2, -3, 1)  # the last one is a day after February 28
    assert fc.offsets_from([date(2026, 1, 31), date(2026, 2, 3)], 1) == (-1, 2)


@given(st.integers(1, 31), st.dates(min_value=date(2020, 1, 1), max_value=date(2035, 12, 31)))
@settings(max_examples=300, deadline=None)
def test_statements_close_once_a_month(day, on):
    before, after = fc.cut_before(day, on), fc.cut_after(day, on)
    assert before < on < after
    assert (on - before).days <= 31 and (after - on).days <= 31
    assert fc.cut_after(day, before) >= on  # nothing closes between the two
    assert fc.cut_before(day, after) <= on
    assert before.day == min(day, days_in_month(before)) and after.day == min(day, days_in_month(after))
    pay = fc.pay_after(before, 12)
    assert before < pay <= before + timedelta(days=31) and pay.day == min(12, days_in_month(pay))


# --------------------------------------------------------------------------- the simulation


def test_a_scheduled_flow_falls_on_its_day():
    plan = fc.Plan(days=10, streams=[fc.Stream(3, -250.0, "expenses", "rent"), fc.Stream(10, 1000.0, "income")])
    sim = fc.simulate(plan, draws=7)
    assert sim.flows["expenses"].shape == (7, 10)
    assert np.all(sim.flows["expenses"][:, 2] == -250.0) and sim.flows["expenses"].sum() == -250.0 * 7
    assert np.all(sim.flows["income"][:, 9] == 1000.0)
    assert sim.balance(5000.0)[:, 1].tolist() == [5000.0] * 7 and sim.balance(5000.0)[:, 2].tolist() == [4750.0] * 7
    assert sim.balance(5000.0)[:, 9].tolist() == [5750.0] * 7
    assert sim.line_total("expenses", 1, 10).tolist() == [-250.0] * 7 and sim.line_total("expenses", 4, 10).sum() == 0
    assert sim.line_total("nothing", 1, 10).tolist() == [0.0] * 7
    assert np.array_equal(sim.daily.sum(axis=0), sim.flows["expenses"].sum(axis=0) + sim.flows["income"].sum(axis=0))


def test_ratios_and_offsets_come_from_the_past_ones():
    plan = fc.Plan(
        days=30,
        streams=[fc.Stream(10, -100.0, "bills", ratios=(0.5, 1.0, 2.0), offsets=(-2, 0, 5))],
    )
    sim = fc.simulate(plan, draws=3000, seed=1)
    flow = sim.flows["bills"]
    assert np.all((flow != 0).sum(axis=1) == 1)  # once in every draw
    days = (flow != 0).argmax(axis=1) + 1
    assert set(days) == {8, 10, 15}
    amounts = flow[np.arange(3000), days - 1]
    assert set(np.round(-amounts, 6)) == {50.0, 100.0, 200.0}
    for value in (8, 10, 15):  # each a third of the time
        assert abs(np.mean(days == value) - 1 / 3) < 0.04
    # a day before the first is the first; one after the last is out of the forecast
    edge = fc.simulate(fc.Plan(days=5, streams=[fc.Stream(2, 1.0, "x", offsets=(-9,)), fc.Stream(5, 1.0, "y", offsets=(0, 1))]), 400, 2)
    assert np.all(edge.flows["x"][:, 0] == 1.0) and edge.flows["x"].sum() == 400
    assert 0 < edge.flows["y"].sum() < 400 and set(edge.flows["y"][:, 4]) == {0.0, 1.0}


def test_an_amount_that_follows_prices_is_multiplied_by_their_level():
    follows = fc.Stream(40, -1000.0, "bills", follows=True)
    fixed = fc.Stream(40, -1000.0, "rent")
    sim = fc.simulate(fc.Plan(days=60, streams=[follows, fixed], rates=(0.02,)), draws=3)
    assert np.allclose(sim.flows["bills"][:, 39], -1000.0 * 1.02 ** (40 / fc.DAYS_IN_MONTH))
    assert np.allclose(sim.flows["rent"][:, 39], -1000.0)
    drawn = fc.simulate(fc.Plan(days=100, streams=[follows], rates=(0.0, 0.05)), draws=2000, seed=4)
    amounts = -drawn.flows["bills"][:, 39]
    assert amounts.min() >= 1000.0 and amounts.max() <= 1000.0 * 1.05 ** (40 / fc.DAYS_IN_MONTH) + 1e-9
    assert amounts.std() > 5.0  # prices are not known: the amounts differ


def test_constant_weeks_give_constant_days_that_follow_prices():
    pool = fc.Pool("groceries", "expenses", np.full(12, -700.0))
    plan = fc.Plan(days=20, pools=[pool])
    sim = fc.simulate(plan, draws=5)
    assert np.allclose(sim.flows["expenses"], -100.0)
    grown = fc.simulate(fc.Plan(days=20, pools=[pool], rates=(0.05,)), draws=5)
    assert np.allclose(grown.flows["expenses"][0], -100.0 * fc.growth(np.arange(1, 21), 0.05))
    assert np.allclose(grown.flows["expenses"], grown.flows["expenses"][0])


def test_pools_are_drawn_from_the_same_weeks():
    n = 26
    base = np.arange(1.0, n + 1)
    plan = fc.Plan(days=70, pools=[fc.Pool("a", "income", base), fc.Pool("b", "expenses", -10 * base)])
    sim = fc.simulate(plan, draws=40, seed=5)
    assert np.allclose(sim.flows["expenses"], -10 * sim.flows["income"])
    # every day of a drawn week is a seventh of that week's total
    weekly = sim.flows["income"].reshape(40, 10, 7) * 7
    assert np.allclose(weekly, weekly[:, :, :1])
    assert set(np.round(weekly[:, :, 0].ravel(), 9)) <= set(base)
    # blocks: the next week of a block is the next week of the past
    runs = np.round(weekly[:, :, 0], 9)
    inside = [(a, b) for row in runs for k, (a, b) in enumerate(zip(row, row[1:])) if (k + 1) % fc.block_length(n)]
    assert all(b == a % n + 1 for a, b in inside)


def test_the_pools_of_a_plan_cover_the_same_weeks():
    plan = fc.Plan(days=14, pools=[fc.Pool("a", "x", np.ones(8)), fc.Pool("b", "y", np.ones(9))])
    with pytest.raises(ValueError, match="same number of weeks"):
        fc.simulate(plan, draws=3)


def test_a_card_bill_is_what_was_bought_plus_what_will_be():
    spent = fc.Pool("card", "card", np.full(20, 700.0))  # 100 a day
    bill = fc.CardBill(day=20, known=1500.0, parts=300.0, first=1, last=14, pool="card")
    sim = fc.simulate(fc.Plan(days=30, purchases=[spent], bills=[bill]), draws=6)
    assert np.allclose(sim.flows["cards"][:, 19], -(1500 + 300 + 1400))
    assert sim.flows["cards"].sum() == pytest.approx(-6 * 3200)
    # a closed statement has no purchases to come; a statement window may begin before the forecast does
    closed = fc.CardBill(day=5, known=900.0, parts=0.0, first=1, last=0, pool="card")
    early = fc.CardBill(day=9, known=0.0, parts=0.0, first=-10, last=6, pool="card")
    sim = fc.simulate(fc.Plan(days=30, purchases=[spent], bills=[closed, early]), draws=3)
    assert np.allclose(sim.flows["cards"][:, 4], -900) and np.allclose(sim.flows["cards"][:, 8], -600)
    # no pool: only what is known; an overdue payment is made on the first day; one out of the horizon is not
    plan = fc.Plan(days=30, bills=[
        fc.CardBill(day=-3, known=50.0, parts=10.0, first=1, last=0, pool="none"),
        fc.CardBill(day=45, known=7.0, parts=0.0, first=1, last=0, pool="none"),
    ])
    sim = fc.simulate(plan, draws=3)
    assert np.allclose(sim.flows["cards"][:, 0], -60.0) and sim.flows["cards"].sum() == pytest.approx(-180.0)
    # refunds can take a bill to zero, not below
    refund = fc.CardBill(day=3, known=-80.0, parts=0.0, first=1, last=0, pool="none")
    assert fc.simulate(fc.Plan(days=5, bills=[refund]), draws=2).flows["cards"].sum() == 0.0


def test_a_seed_gives_the_same_future():
    rng = np.random.default_rng(0)
    plan = fc.Plan(
        days=45,
        streams=[fc.Stream(12, -500.0, "bills", ratios=(0.8, 1.0, 1.3), offsets=(-1, 0, 1))],
        pools=[fc.Pool("spend", "expenses", -rng.gamma(2.0, 400.0, 26))],
    )
    a, b = fc.simulate(plan, draws=200, seed=3), fc.simulate(plan, draws=200, seed=3)
    assert all(np.array_equal(a.flows[k], b.flows[k]) for k in a.flows)
    c = fc.simulate(plan, draws=200, seed=4)
    assert not np.array_equal(a.flows["expenses"], c.flows["expenses"])


def test_what_a_simulation_says():
    balance = np.cumsum(np.tile([[100.0], [50.0], [-30.0], [200.0], [-400.0]], (1, 6)), axis=1)  # 5 draws, 6 days
    paths = fc.quantile_paths(balance, (0.1, 0.5, 0.9))
    assert set(paths) == {0.1, 0.5, 0.9} and paths[0.5].tolist() == balance[1].tolist()  # the middle draw: 50 a day
    assert np.all(paths[0.1] <= paths[0.5]) and np.all(paths[0.5] <= paths[0.9])
    assert fc.chance_below(balance, 0.0) == pytest.approx(0.4)  # two of the five go under zero
    assert fc.chance_below(balance, 10_000.0) == 1.0 and fc.chance_below(balance, -10_000.0) == 0.0
    assert fc.lowest_day(np.array([5.0, 3.0, 4.0, 3.0])) == (2, 3.0)
    sim = fc.simulate(fc.Plan(days=60, pools=[fc.Pool("x", "expenses", -np.arange(10.0, 36.0))]), draws=500, seed=2)
    levels = fc.quantile_paths(sim.balance(0.0))
    assert tuple(levels) == fc.LEVELS
    stacked = np.array([levels[k] for k in fc.LEVELS])
    assert np.all(np.diff(stacked, axis=0) >= -1e-9)


def test_the_forecast_that_knows_nothing_of_the_calendar():
    constant = fc.empirical_paths(np.full(100, 5.0), 10)
    assert all(np.allclose(v, 5.0 * np.arange(1, 11)) for v in constant.values())
    short = fc.empirical_paths(np.arange(30.0), 20, min_windows=15)
    assert np.isfinite(short[0.5][:16]).all() and np.isnan(short[0.5][16:]).all()  # 30 − h + 1 ≥ 15 up to h = 16
    daily = np.random.default_rng(4).normal(10.0, 100.0, 400)
    paths = fc.empirical_paths(daily, 30, (0.1, 0.9))
    sums = np.convolve(daily, np.ones(7), "valid")
    assert paths[0.1][6] == pytest.approx(np.quantile(sums, 0.1)) and paths[0.9][6] == pytest.approx(np.quantile(sums, 0.9))
    assert np.isnan(fc.empirical_paths(np.ones(5), 3)[0.5]).all()  # five days of history make no 20 windows


# --------------------------------------------------------------------------- scores


def test_scoring_a_forecast():
    lower, upper = np.array([0.0, 0.0, 0.0, 0.0]), np.array([10.0, 10.0, 10.0, 10.0])
    actual = np.array([5.0, 0.0, 12.0, -1.0])
    assert fc.coverage(lower, upper, actual) == 0.5
    assert fc.coverage(0.0, 10.0, actual) == 0.5  # scalars broadcast
    # width 10, plus 2/α times how far outside: (0 + 0 + 2 + 1)/4 · 2/0.2 = 7.5
    assert fc.interval_score(lower, upper, actual, 0.2) == pytest.approx(10 + 7.5)
    assert fc.interval_score(lower, upper, np.array([3.0]), 0.2) == pytest.approx(10.0)  # inside: the width
    # a narrower interval that holds scores better, one that misses by a lot worse
    assert fc.interval_score(4, 6, 5.0, 0.2) < fc.interval_score(0, 10, 5.0, 0.2) < fc.interval_score(4, 6, 500.0, 0.2)
    assert fc.pinball_loss(np.array([10.0]), np.array([14.0]), 0.9) == pytest.approx(0.9 * 4)
    assert fc.pinball_loss(np.array([10.0]), np.array([6.0]), 0.9) == pytest.approx(0.1 * 4)
    values = np.random.default_rng(0).gamma(2.0, 3.0, 600)
    assert fc.pinball_loss(np.array([5.0]), values, 0.5) == pytest.approx(0.5 * np.mean(np.abs(values - 5.0)))


@given(st.lists(st.floats(-1e3, 1e3), min_size=25, max_size=80), st.sampled_from([0.1, 0.5, 0.9]))
@settings(max_examples=60, deadline=None)
def test_the_quantile_minimizes_the_pinball_loss(values, level):
    values = np.array(values)
    q = float(np.quantile(values, level, method="inverted_cdf"))
    best = fc.pinball_loss(np.array([q]), values, level)
    for shift in (-50.0, -1.0, 1.0, 50.0):
        assert best <= fc.pinball_loss(np.array([q + shift]), values, level) + 1e-9


def test_an_interval_from_the_past_holds_the_future_as_often_as_it_says():
    """Weeks of a known process: the past is drawn again to forecast a month, and an 80 % interval must hold it
    about 80 % of the time. A year of weeks is only some thirteen months of independent blocks, so the intervals
    come out a little narrow, the more so the further out in the tails (600 runs: 45, 78 and 90 % for 50, 80 and
    95 %); a gross error would be far from that."""
    rng = np.random.default_rng(20)
    runs, weeks, ahead = 300, 52, 4
    inside = {0.5: 0, 0.8: 0, 0.95: 0}
    for _ in range(runs):
        past = -rng.gamma(2.0, 350.0, weeks)  # spent in each week
        pool = fc.Pool("spend", "expenses", past)
        sim = fc.simulate(fc.Plan(days=7 * ahead, pools=[pool]), draws=600, seed=int(rng.integers(1 << 30)))
        total = sim.flows["expenses"].sum(axis=1)
        actual = -rng.gamma(2.0, 350.0, ahead).sum()
        for level in inside:
            lo, hi = np.quantile(total, [(1 - level) / 2, 1 - (1 - level) / 2])
            inside[level] += lo <= actual <= hi
    held = {k: v / runs for k, v in inside.items()}
    assert 0.38 <= held[0.5] <= 0.58 and 0.70 <= held[0.8] <= 0.88 and 0.85 <= held[0.95] <= 0.985


# --------------------------------------------------------------------------- the statement day of a card


def make_card(cut_day, pay_day, months=14, parts=None, seed=0, noise=0.0, first=date(2025, 1, 1)):
    """A card whose statement closes on ``cut_day``: a purchase every day, a payment of each statement."""
    rng = np.random.default_rng(seed)
    last = fc.on_day(date(2025, 1, 1) + timedelta(days=31 * (months + 1)), 1)
    purchases, day = [], first
    while day <= last:
        purchases.append((day, float(rng.uniform(20, 200))))
        day += timedelta(days=1)
    parts = parts or {}
    payments, cut = [], fc.cut_after(cut_day, first)
    while len(payments) < months:
        pay = fc.pay_after(cut, pay_day)
        before = fc.cut_before(cut_day, cut)
        bill = sum(a for d, a in purchases if before < d <= cut) + parts.get(pay.replace(day=1), 0.0)
        payments.append((pay, bill * (1 + rng.uniform(-noise, noise))))
        cut = fc.cut_after(cut_day, cut)
    return payments, purchases


@pytest.mark.parametrize("cut_day, pay_day", [(5, 15), (17, 3), (28, 12), (31, 15), (1, 25), (12, 12), (30, 8)])
def test_the_statement_day_of_a_card_is_found(cut_day, pay_day):
    payments, purchases = make_card(cut_day, pay_day, seed=cut_day)
    fit = fc.fit_statement(payments, purchases)
    assert fit is not None and fit.cut_day == cut_day and fit.pay_day == pay_day
    assert fit.error == pytest.approx(0.0, abs=1e-9) and fit.payments == fc.MAX_PAYMENTS
    assert fit.offsets == (0,) * fc.MAX_PAYMENTS
    few = fc.fit_statement(payments[:5], purchases)
    assert few is not None and few.cut_day == cut_day and few.payments == 4
    assert fc.fit_statement(payments[:3], purchases) is None  # two statements to compare are too few


def test_the_statement_day_survives_noise_and_installments():
    parts = {date(2025, m, 1): 1500.0 + 100 * m for m in range(1, 13)} | {date(2026, m, 1): 900.0 for m in range(1, 13)}
    payments, purchases = make_card(9, 20, parts=parts, seed=2, noise=0.01)
    with_parts = fc.fit_statement(payments, purchases, parts)
    assert with_parts is not None and with_parts.cut_day == 9 and 0 < with_parts.error < 0.02
    # the same payments without the installments leave much more unexplained
    without = fc.fit_statement(payments, purchases)
    assert without is not None and without.error > with_parts.error + 0.1


def test_the_statement_day_is_not_found_in_payments_that_follow_no_statement():
    rng = np.random.default_rng(8)
    _, purchases = make_card(10, 20, seed=1)
    payments = [(date(2025, m, 20), float(rng.uniform(100, 12000))) for m in range(1, 13)]
    fit = fc.fit_statement(payments, purchases)
    assert fit is not None and fit.error > 0.25
    assert fc.fit_statement(payments[:2], purchases) is None
    assert fc.fit_statement([(date(2025, m, 20), 0.0) for m in range(1, 6)], purchases) is None
    assert fc.fit_statement([], []) is None


def test_the_payments_of_a_card_are_early_or_late_by_a_few_days():
    payments, purchases = make_card(5, 15, seed=3)
    moved = [(d + timedelta(days=k % 3 - 1), a) for k, (d, a) in enumerate(payments)]  # a day early, on time, a day late
    fit = fc.fit_statement(moved, purchases)
    assert fit is not None and fit.cut_day == 5 and fit.error == pytest.approx(0.0, abs=1e-9)
    assert sorted(set(fit.offsets)) == [-1, 0, 1] and fit.pay_day in (14, 15)


def test_the_statements_and_payments_to_come():
    got = fc.cycles(5, 15, date(2027, 1, 10), date(2027, 3, 1))
    assert got == [fc.Cycle(date(2027, 1, 5), date(2027, 1, 15)), fc.Cycle(date(2027, 2, 5), date(2027, 2, 15))]
    # a statement that closes at the end of the month is paid in the next one
    got = fc.cycles(31, 15, date(2026, 12, 19), date(2027, 3, 31))
    assert got == [
        fc.Cycle(date(2026, 11, 30), date(2026, 12, 15)),
        fc.Cycle(date(2026, 12, 31), date(2027, 1, 15)),
        fc.Cycle(date(2027, 1, 31), date(2027, 2, 15)),
        fc.Cycle(date(2027, 2, 28), date(2027, 3, 15)),
    ]
    # closing after paying: the payment is a month later
    assert fc.cycles(20, 5, date(2027, 1, 25), date(2027, 2, 10)) == [
        fc.Cycle(date(2027, 1, 20), date(2027, 2, 5)),
    ]
    # a month too short for the day of the payment: the day after the statement
    assert fc.pay_after(date(2027, 2, 28), 30) == date(2027, 3, 1) and fc.pay_after(date(2027, 4, 30), 31) == date(2027, 5, 1)
    assert fc.pay_after(date(2027, 3, 28), 29) == date(2027, 3, 29) and fc.pay_after(date(2028, 2, 28), 29) == date(2028, 2, 29)
    assert fc.pay_after(date(2027, 5, 31), 31) == date(2027, 6, 30) and fc.pay_after(date(2027, 1, 30), 29) == date(2027, 2, 28)
    # on the day itself the statement has closed
    assert fc.cycles(10, 25, date(2027, 1, 10), date(2027, 1, 30))[0] == fc.Cycle(date(2027, 1, 10), date(2027, 1, 25))
    assert fc.cycles(10, 25, date(2027, 1, 9), date(2027, 1, 30))[0] == fc.Cycle(date(2026, 12, 10), date(2026, 12, 25))
    assert fc.cycles(10, 25, date(2027, 1, 9), date(2027, 1, 30))[1] == fc.Cycle(date(2027, 1, 10), date(2027, 1, 25))


@given(st.integers(1, 31), st.integers(1, 31), st.dates(min_value=date(2022, 1, 1), max_value=date(2032, 12, 31)), st.integers(10, 400))
@settings(max_examples=200, deadline=None)
def test_the_cycles_follow_each_other(cut_day, pay_day, origin, days):
    end = origin + timedelta(days=days)
    got = fc.cycles(cut_day, pay_day, origin, end)
    assert got and got[0].cut <= origin < fc.cut_after(cut_day, got[0].cut) <= origin + timedelta(days=31)
    assert all(a.cut < b.cut and a.pay < b.pay for a, b in zip(got, got[1:]))
    assert all(c.cut < c.pay for c in got) and all(c.pay <= end for c in got[1:])
    assert all(28 <= (b.cut - a.cut).days <= 31 for a, b in zip(got, got[1:]))
    assert all(c.pay > origin or c.cut <= origin for c in got)
