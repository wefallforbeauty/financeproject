"""The mathematics of unusual payments (core.anomaly), on numbers made by hand and by simulation."""

from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import Decimal as D

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from financeproject.core.anomaly import (
    CHANGE_MIN,
    FIXED_RUN,
    HABIT_PAIRS,
    MAX_PAYEE,
    MIN_PAYEE,
    MIN_RATIOS,
    NEW_MIN_ITEMS,
    PAYEE_LEAST,
    SENSITIVITY,
    SERIES_FLOOR,
    habitual,
    judge_fixed,
    judge_level,
    judge_payee,
    judge_season,
    level_for,
    same_payee,
    spread,
    t_tail,
    tail,
    twins,
    usual_one_off,
)

BILL = [100.0, 108.0, 95.0, 103.0, 99.0, 110.0, 97.0, 104.0, 101.0, 106.0, 94.0, 102.0]
"""A bill that varies by a few per cent."""

# ------------------------------------------------------------------ Student's t


@pytest.mark.parametrize(
    ("t", "df", "upper"),
    [  # the printed tables of the distribution
        (6.313752, 1, 0.05), (2.919986, 2, 0.05), (4.032143, 5, 0.005), (5.407883, 7, 0.0005),
        (2.228139, 10, 0.025), (2.042272, 30, 0.025), (2.364624, 7, 0.025), (12.706205, 1, 0.025),
    ],
)
def test_the_tail_agrees_with_the_tables(t, df, upper):
    assert t_tail(t, df) == pytest.approx(upper, rel=2e-5)
    assert t_tail(-t, df) == pytest.approx(1 - upper, rel=1e-6)


@given(st.floats(-50, 50))
def test_the_tail_agrees_with_the_closed_forms(t):
    assert t_tail(t, 1) == pytest.approx(0.5 - math.atan(t) / math.pi, abs=1e-7)  # 1 + t² is 1 when t is tiny
    assert t_tail(t, 2) == pytest.approx(0.5 * (1 - t / math.sqrt(2 + t * t)), abs=1e-7)


def test_the_tail_tends_to_the_normal_one():
    for z in (0.5, 1.0, 1.96, 3.0):
        assert t_tail(z, 1_000_000) == pytest.approx(0.5 * math.erfc(z / math.sqrt(2)), rel=1e-4)
    assert t_tail(0.0, 4) == pytest.approx(0.5)
    with pytest.raises(ValueError, match="degrees of freedom"):
        t_tail(1.0, 0)


def test_a_new_observation_is_as_far_as_the_tail_says():
    """The chance of a new amount so many spreads away, judged on m earlier ones, by drawing them."""
    rng = np.random.default_rng(1)
    for m in (5, 12):
        draws = rng.normal(3.0, 0.7, (200_000, m + 1))
        z = (draws[:, m] - draws[:, :m].mean(axis=1)) / draws[:, :m].std(axis=1, ddof=1)
        for limit in (2.0, 4.0):
            chance = tail(limit, m)
            assert np.mean(np.abs(z) > limit) == pytest.approx(chance, abs=4 * math.sqrt(chance / 200_000))
            assert tail(limit, m, sides=1) == pytest.approx(chance / 2)
    assert tail(-3.0, 8) == tail(3.0, 8) and tail(-3.0, 8, sides=1) > 0.95


# ------------------------------------------------------------------ the budget


def test_the_budget_of_false_alarms_is_shared():
    normal = SENSITIVITY["normal"]
    assert level_for(normal, 1200, 365) == pytest.approx(3 / 1200, rel=1e-2)
    assert level_for(normal, 600, 365) == pytest.approx(2 * level_for(normal, 1200, 365))
    assert level_for(normal, 2400, 730) == pytest.approx(level_for(normal, 1200, 365))
    # few payments: no more than the cap, though the budget would allow it
    assert level_for(normal, 12, 365) == level_for(normal, 0, 365) == normal.cap
    # the first days are taken as a month
    assert level_for(normal, 100, 1) == level_for(normal, 100, 30) == pytest.approx(3 / (100 * 365.25 / 30))
    low, high = SENSITIVITY["low"], SENSITIVITY["high"]
    assert low.budget < normal.budget < high.budget and low.cap < normal.cap < high.cap
    assert low.share > normal.share > high.share and low.new > normal.new > high.new


# ------------------------------------------------------------------ the spread


def test_the_spread_leaves_out_what_lies_far():
    logs = [math.log(x) for x in BILL]
    centre, size, kept = spread(logs, 0.01)
    assert kept == len(BILL) and centre == pytest.approx(np.median(logs)) and size == pytest.approx(np.std(logs, ddof=1))
    again = spread([*logs, math.log(500.0), math.log(20.0)], 0.01)  # a step and a one-off of the past
    assert again[2] == kept and again[1] == pytest.approx(size)
    assert spread(logs, 0.3)[1] == 0.3  # no smaller than the floor
    assert spread([1.0], 0.2) == (1.0, 0.2, 1)


# ------------------------------------------------------------------ fixed amounts


def test_a_fixed_amount_that_changed():
    verdict = judge_fixed([229.99] * 6, 279.99)
    assert verdict.basis == "fixed" and verdict.usual == 229.99 and verdict.count == 6
    assert verdict.ratio == pytest.approx(279.99 / 229.99) and verdict.chance == 0.0 and verdict.far(1e-9)
    assert judge_fixed([200.0] * 3, 150.0).far(1e-9)  # down too
    same = judge_fixed([200.0] * 3, 200.0 * (1 + CHANGE_MIN) - 0.01)  # under five per cent: not a change
    assert same.chance == 1.0 and not same.far(0.5)
    assert judge_fixed([200.0, 202.0, 199.0], 260.0).count == 3  # within two per cent is the same amount
    assert judge_fixed([200.0] * 2, 300.0) is None  # too few
    assert judge_fixed(BILL, 300.0) is None and judge_fixed([], 5.0) is None and judge_fixed([0.0] * 4, 5.0) is None


def test_an_amount_is_fixed_again_after_it_changed():
    """A rent that rises every year: the second rise is a change of a fixed amount like the first."""
    rent = [100.0] * 12 + [130.0] * 12
    verdict = judge_fixed(rent, 169.0)
    assert verdict.usual == 130.0 and verdict.count == 12 and verdict.far(1e-9)
    assert judge_fixed([100.0] * 12 + [130.0] * (FIXED_RUN - 1), 169.0) is None  # not long enough yet


# ------------------------------------------------------------------ varying amounts


def test_a_bill_far_from_its_level():
    usual = judge_level(BILL, 103.0)
    assert usual.basis == "level" and not usual.far(0.05) and usual.ratio == pytest.approx(1.0, abs=0.06)
    above, below = judge_level(BILL, 250.0), judge_level(BILL, 40.0)
    assert above.z > 0 > below.z and above.far(0.001) and below.far(0.001)
    assert above.chance < 1e-4 and 2.2 < above.ratio < 2.6
    assert judge_level(BILL[:MIN_RATIOS], 900.0) is None and judge_level(BILL, 0.0) is None
    # five amounts cannot tell a modest change from noise, twelve can
    assert not judge_level(BILL[:5], 150.0).far(0.01) and judge_level(BILL, 150.0).far(0.01)


def test_rising_prices_are_not_unusual():
    rising = [100.0 * 1.03**k for k in range(18)]
    nxt = 100.0 * 1.03**18
    verdict = judge_level(rising, nxt)
    assert verdict.usual == pytest.approx(nxt) and verdict.z == pytest.approx(0.0, abs=1e-9) and verdict.chance == pytest.approx(1.0)
    assert judge_level(rising, nxt * 1.6).far(0.01)


def test_one_outlier_does_not_hide_the_next():
    spoilt = [*BILL[:6], 480.0, *BILL[6:]]
    assert judge_level(spoilt, 400.0).far(0.001)
    assert judge_level(spoilt, 103.0).chance > 0.2  # nor does it make the usual look unusual


@settings(deadline=None, max_examples=60)
@given(
    st.lists(st.floats(50, 500), min_size=7, max_size=20), st.floats(20, 5000), st.floats(0.01, 1000),
)
def test_the_unit_does_not_matter_and_more_is_farther(prior, amount, unit):
    for judge in (judge_level, judge_payee):
        one, other = judge(prior, amount), judge([p * unit for p in prior], amount * unit)
        if one is None:
            assert other is None
            continue
        assert other.z == pytest.approx(one.z, abs=1e-6) and other.ratio == pytest.approx(one.ratio)
        assert other.usual == pytest.approx(one.usual * unit) and other.count == one.count
        more = judge(prior, amount * 1.5)
        assert more.z > one.z and 0.0 <= one.chance <= 1.0
        if one.z > 0:
            assert more.chance <= one.chance


def test_a_bill_with_a_season():
    ratios = [1.02, 0.97, 1.05, 0.99, 1.0, 1.03, 0.96]  # each month against the same month a year before
    winter = judge_season(ratios, 600.0, 630.0)
    assert winter.basis == "season" and winter.usual == pytest.approx(600.0) and not winter.far(0.05)
    assert judge_season(ratios, 600.0, 1800.0).far(0.001) and judge_season(ratios, 600.0, 150.0).far(0.001)
    assert judge_season(ratios, 0.0, 100.0) is None and judge_season(ratios[:3], 600.0, 100.0) is None
    assert judge_season([1.0] * 6, 600.0, 600.0 * math.exp(SERIES_FLOOR)).z == pytest.approx(1.0)


def test_a_purchase_far_above_the_payee():
    shop = [480.0, 620.0, 350.0, 900.0, 510.0, 440.0, 700.0, 560.0]
    assert not judge_payee(shop, 1100.0).far(0.01)
    large = judge_payee(shop, 6000.0)
    assert large.basis == "payee" and large.far(0.001) and 480 < large.usual < 620
    assert judge_payee(shop, 5.0).chance > 0.99 and not judge_payee(shop, 5.0).far(0.05)  # a small one never is
    steady = [500.0] * 10
    assert judge_payee(steady, 500.0 * (PAYEE_LEAST - 0.01)).far(0.05) is False  # under twice the usual: not news
    assert judge_payee(steady, 500.0 * (PAYEE_LEAST + 0.2)).far(0.05)
    assert judge_payee(shop[: MIN_PAYEE - 1], 9000.0) is None and judge_payee(shop, -1.0) is None
    # only the last payments count: a shop that was dear long ago is not dear now
    assert judge_payee([9000.0] * 5 + shop * 2, 6000.0).count == MAX_PAYEE


@pytest.mark.parametrize(("judge", "size", "most"), [(judge_level, 0.2, 0.02), (judge_payee, 0.5, 0.02)])
def test_false_alarms_come_about_as_often_as_asked(judge, size, most):
    """Log-normal amounts with nothing unusual among them, at one per cent a payment."""
    rng = np.random.default_rng(3)
    draws = np.exp(rng.normal(0.0, size, (4000, 17))) * 300
    far = sum(judge(list(row[:16]), float(row[16])).far(0.01) for row in draws)
    assert 0.002 <= far / len(draws) <= most


# ------------------------------------------------------------------ twins and payees


def test_twins():
    day = date(2026, 3, 1)
    entries = [
        (1, day, "market", D("120.00")), (2, day, "market", D("120.00")), (3, day + timedelta(days=3), "market", D("120.00")),
        (4, day + timedelta(days=7), "market", D("120.00")), (5, day, "cafe", D("120.00")), (6, day, "market", D("120.01")),
    ]
    found = twins(entries)
    assert [(t.first, t.second) for t in found] == [(1, 2), (2, 3)]  # three in a row are two twins; a week later is not one
    assert found[1].on == day + timedelta(days=3) and found[1].first_on == day and found[0].amount == D("120.00")
    assert twins(entries, days=0) == found[:1] and twins([]) == []


def test_a_payee_that_charges_twice_by_habit():
    days = [date(2026, 1, k) for k in range(1, 5)]
    assert HABIT_PAIRS == 2
    assert habitual(days, date(2026, 1, 3)) and not habitual(days, date(2026, 1, 2)) and not habitual([], days[0])


def test_the_same_payee_under_two_names():
    def words(text: str) -> frozenset[str]:
        return frozenset(text.lower().split())

    assert same_payee(words("corner market ankara"), words("corner market izmir"))
    assert same_payee(words("corner market"), words("corner market"))
    assert not same_payee(words("corner market"), words("roof repair company"))
    assert not same_payee(words("corner market"), words("central market hall store")) and not same_payee(frozenset(), words("a"))


def test_the_usual_one_off_payment():
    assert usual_one_off([100.0] * (NEW_MIN_ITEMS - 1)) is None
    assert usual_one_off([*range(1, NEW_MIN_ITEMS + 2)]) == (NEW_MIN_ITEMS + 2) / 2
