"""The scenario engine's arithmetic: the markets' history, its surprises, paths, the household along them, Sobol."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pytest

from financeproject.core import forecast as fc
from financeproject.core import scenario as sc
from financeproject.core.dates import add_months, days_in_month, month_end
from financeproject.core.rates import RateSteps


def months(first: date, n: int) -> list[date]:
    return [add_months(first, k) for k in range(n)]


def history(n: int = 60, seed: int = 3) -> tuple[sc.MarketHistory, dict]:
    """A made-up history of ``n`` months from 2010 with every variable moving."""
    rng = np.random.default_rng(seed)
    ms = months(date(2009, 12, 1), n + 1)
    level = {"cpi": 100.0, "usd": 1.5, "eur": 2.0, "gold": 1100.0}
    out = {k: {} for k in level}
    for m in ms:
        for k in level:
            level[k] *= math.exp(rng.normal(0.01, 0.03))
            out[k][m] = level[k]
    steps = {month_end(m): float(10 + 5 * math.sin(i / 7)) for i, m in enumerate(ms)}
    rates = RateSteps(steps)
    return sc.MarketHistory.of(out["cpi"], out["usd"], out["eur"], out["gold"], rates.at), out


# --------------------------------------------------------------------------- the history


def test_the_history_is_the_log_changes_of_every_month_that_has_all_of_them():
    h, levels = history(30)
    assert len(h) == 30 and h.months[0] == date(2010, 1, 1)
    k = h.index(date(2011, 3, 1))
    assert h.values[k, sc.CPI] == pytest.approx(math.log(levels["cpi"][date(2011, 3, 1)] / levels["cpi"][date(2011, 2, 1)]))
    assert h.values[k, sc.GOLD] == pytest.approx(math.log(levels["gold"][date(2011, 3, 1)] / levels["gold"][date(2011, 2, 1)]))
    assert h.until(date(2011, 3, 1)).months[-1] == date(2011, 2, 1)


def test_a_month_missing_cuts_the_history_to_the_months_after_it():
    _, levels = history(30)
    del levels["eur"][date(2010, 6, 1)]
    h = sc.MarketHistory.of(levels["cpi"], levels["usd"], levels["eur"], levels["gold"], lambda d: 10.0)
    assert h.months[0] == date(2010, 8, 1)  # July's change needs June's price too
    assert h.months[-1] == date(2012, 6, 1)


def test_a_surprise_is_a_change_over_the_median_of_the_year_before_and_the_rate_s_change():
    h, _ = history(40)
    s = sc.block_surprises(h, 20, 6)
    x = h.values
    assert s.shape == (6, 5)
    assert s[0, sc.USD] == pytest.approx(x[20, sc.USD] - np.median(x[8:20, sc.USD]))
    assert s[5, sc.CPI] == pytest.approx(x[25, sc.CPI] - np.median(x[8:20, sc.CPI]))  # the trend of the block's start
    assert s[0, sc.RATE] == pytest.approx(x[20, sc.RATE] - x[19, sc.RATE])
    with pytest.raises(ValueError):
        sc.block_surprises(h, 5, 6)  # fewer than twelve months before it


def test_the_bootstrap_lays_whole_blocks_of_the_past_one_after_another():
    h, _ = history(60)
    rng = np.random.default_rng(1)
    s = sc.bootstrap(h, 30, 50, rng)
    assert s.shape == (50, 30, 5)
    blocks = [sc.block_surprises(h, k, sc.BLOCK) for k in sc.starts(h, sc.BLOCK)]
    for row in s[:5]:
        for b in range(2):
            assert any(np.array_equal(row[b * 12 : (b + 1) * 12], block) for block in blocks)  # a past year, whole
        assert any(np.array_equal(row[24:], block[:6]) for block in blocks)  # and the beginning of one


def test_a_block_goes_on_from_the_inflation_its_path_came_to():
    s = np.zeros((2, 36, 5))
    s[0, :12, sc.CPI] = 0.01  # a year of prices rising 1 % a month faster than expected
    s[0, :12, sc.GOLD] = 0.02
    s[0, 12:24, sc.USD] = 0.005
    s[0, 13, sc.RATE] = 0.1
    s[1, 5, sc.CPI] = 0.3  # one month alone does not move the median
    out = sc.chain(s)
    assert out[0, :, sc.CPI] == pytest.approx([0.01] * 36)  # and it goes on: not back to the central path
    assert out[0, :, sc.USD] == pytest.approx([0.0] * 12 + [0.015] * 12 + [0.01] * 12)  # the dollar moves with it
    assert out[0, :, sc.EUR] == pytest.approx([0.0] * 12 + [0.01] * 24)
    assert out[0, :, sc.GOLD] == pytest.approx([0.02] * 12 + [0.0] * 24) and out[0, :, sc.RATE].tolist() == s[0, :, sc.RATE].tolist()
    assert out[1].tolist() == s[1].tolist() and s[0, 12, sc.CPI] == 0.0  # what it was given is left as it was


def test_every_start_is_every_past_period_and_a_replay_runs_out_with_the_history():
    h, _ = history(40)
    firsts, every = sc.every_start(h, 24)
    assert len(firsts) == 40 - 12 - 24 + 1 and firsts[0] == h.months[12]
    assert np.array_equal(every[3], sc.block_surprises(h, 15, 24))
    s, known = sc.replay(h, h.months[30], 24)
    assert known == 10 and s.shape == (1, 24, 5)
    assert np.array_equal(s[0, :10], sc.block_surprises(h, 30, 10)) and not s[0, 10:].any()


# --------------------------------------------------------------------------- paths


def test_the_grid_starts_with_the_first_month_whose_prices_are_not_known():
    g = sc.Grid.of(date(2026, 11, 18), date(2026, 9, 1), 24)
    assert g.months[0] == date(2026, 10, 1) and g.months[g.first] == date(2026, 11, 1)
    assert len(g.months) == 26 and g.ends[0] == date(2026, 11, 30) and g.ends[-1] == date(2028, 11, 30)
    periods = g.periods()
    assert periods[0] == (1, 12) and periods[1] == (13, 43)
    assert all(b[0] == a[1] + 1 for a, b in zip(periods, periods[1:])) and periods[-1][1] == g.days
    last_day = sc.Grid.of(date(2026, 11, 30), date(2026, 10, 1), 1)
    assert last_day.periods()[0] == (1, 0)  # the origin's month has no day left
    with pytest.raises(ValueError):
        sc.Grid.of(date(2026, 11, 18), date(2026, 11, 1), 3)


def test_the_central_path_keeps_the_lira_s_real_value_and_gold_s_in_dollars():
    c = sc.Central.of(0.03, 0.4)
    abroad = math.log(1.02) / 12
    assert c.cpi == pytest.approx(math.log(1.03)) and c.usd == pytest.approx(c.cpi - abroad)
    assert c.eur == c.usd and c.gold == pytest.approx(abroad) and c.rate == 0.4


def test_prices_move_at_a_constant_rate_between_the_middles_of_months():
    g = sc.Grid.of(date(2026, 11, 18), date(2026, 9, 1), 3)
    lead = (date(2026, 11, 18) - date(2026, 9, 1)).days - (days_in_month(date(2026, 9, 1)) - 1) / 2
    p = sc.make_paths(g, sc.Central.of(0.02, 0.3), np.zeros((1, len(g.months), 5)), lead)
    middles = g.middles()
    at = p.level(middles)
    assert at[0] == pytest.approx(np.exp(np.cumsum(np.full(len(g.months), math.log(1.02)))))
    halfway = p.level([(middles[1] + middles[2]) / 2])[0, 0]
    assert halfway == pytest.approx(math.sqrt(at[0, 1] * at[0, 2]))
    assert p.level([-lead])[0, 0] == pytest.approx(1.0)
    assert p.prices()[0, 0] == pytest.approx(p.level([12])[0, 0] / p.level([0])[0, 0])


def test_the_markets_move_from_the_origin_and_its_month_counts_for_the_days_left():
    origin = date(2026, 11, 18)
    g = sc.Grid.of(origin, date(2026, 9, 1), 2)
    s = np.zeros((1, len(g.months), 5))
    s[0, 0, sc.USD] = 0.5  # before the origin's month: its prices are known, no effect
    s[0, g.first + 1, sc.USD] = math.log(1.3)
    p = sc.make_paths(g, sc.Central(0.0, 0.01, 0.0, 0.0, 0.0), s)
    share = 12 / 30
    assert p.fx("USD")[0, 0] == pytest.approx(math.exp(0.01 * share))
    assert p.fx("USD")[0, 1] == pytest.approx(math.exp(0.01 * share + 0.01) * 1.3)
    assert p.fx("EUR")[0, 1] == pytest.approx(1.0)


def test_the_rate_follows_its_surprises_and_does_not_go_below_zero():
    g = sc.Grid.of(date(2026, 11, 30), date(2026, 10, 1), 4)
    s = np.zeros((1, len(g.months), 5))
    s[0, 1, sc.RATE], s[0, 2, sc.RATE], s[0, 3, sc.RATE] = -0.5, 0.1, 0.05
    p = sc.make_paths(g, sc.Central(0.0, 0.0, 0.0, 0.0, 0.3), s)
    assert p.rate[0].tolist() == pytest.approx([0.3, 0.0, 0.1, 0.15, 0.15])
    grown = p.deposits()[0]
    assert grown[0] == pytest.approx(1.0)  # no day left in the origin's month
    assert grown[1] == pytest.approx(1.0) and grown[2] == pytest.approx((1 + 0.1 / 365) ** 31)


def test_the_rate_stays_within_the_real_rates_of_the_past():
    h, _ = history(40)
    real, x = sc.real_rates(h), h.values
    assert len(real) == len(h) - 11
    assert real[20 - 11] == pytest.approx((1 + x[20, sc.RATE]) / math.exp(x[9:21, sc.CPI].sum()) - 1)
    g = sc.Grid.of(date(2026, 11, 30), date(2026, 9, 1), 12)
    assert g.first == 1
    central, rise, past = sc.Central.of(0.02, 0.3), 1.02**12, [math.log(1.02)] * 11  # the rate is 2.5 % a year beyond prices
    s = np.zeros((3, len(g.months), 5))
    s[:, 0, sc.RATE] = 0.5  # before the origin's month: dropped
    s[0, 2, sc.RATE] = 0.2  # to 50 %: more than 5 % a year beyond prices
    s[1, 2, sc.RATE] = -0.25  # to 5 %: less than -10 %
    s[0, 4, sc.RATE] = -0.1  # a cut after the cap starts from the cap
    p = sc.make_paths(g, central, s, bounds=(-0.1, 0.05), past=past)
    top, bottom = 1.05 * rise - 1, 0.9 * rise - 1
    assert p.rate[0].tolist() == pytest.approx([0.3, 0.3, top, top, top - 0.1] + [top - 0.1] * 9)
    assert p.rate[1].tolist() == pytest.approx([0.3, 0.3] + [bottom] * 12)
    assert p.rate[2].tolist() == pytest.approx([0.3] * 14)  # without surprises, as expected
    # what a scenario says is not cut: the bounds take it in
    shocks = np.zeros((1, len(g.months), 5))
    shocks[0, 3, sc.RATE] = 0.5
    p = sc.make_paths(g, central, np.zeros((1, len(g.months), 5)), shocks=shocks, bounds=(-0.1, 0.05), past=past)
    assert p.rate[0].tolist() == pytest.approx([0.3] * 3 + [0.8] * 11)
    # the bounds follow the path's own prices: faster rises let the rate rise more
    s = np.zeros((1, len(g.months), 5))
    s[0, :, sc.CPI] = math.log(1.03 / 1.02)
    s[0, 2, sc.RATE] = 1.0
    p = sc.make_paths(g, central, s, bounds=(-0.1, 0.05), past=past)
    assert p.rate[0, 2] == pytest.approx(1.05 * 1.02**9 * 1.03**3 - 1)  # the twelve months to it: nine known, three of the path
    # a rate of zero with prices falling: the floor is zero, never below
    p = sc.make_paths(g, sc.Central.of(-0.01, 0.0), np.zeros((1, len(g.months), 5)), bounds=(-0.1, 0.05), past=[math.log(0.99)] * 11)
    assert p.rate[0].tolist() == pytest.approx([0.0] * 14)


# --------------------------------------------------------------------------- the household


def test_each_holding_moves_its_own_way():
    origin = date(2026, 11, 30)
    g = sc.Grid.of(origin, date(2026, 10, 1), 12)
    s = np.zeros((2, len(g.months), 5))
    s[1, g.first + 1, sc.USD] = math.log(1.5)
    s[1, g.first + 3, sc.GOLD] = math.log(0.8)
    p = sc.make_paths(g, sc.Central.of(0.02, 0.4), s)
    house = sc.Household(
        1000.0,
        (
            sc.Holding(500.0, "USD", True),
            sc.Holding(800.0, "gold", ready=True),
            sc.Holding(2000.0, "rate", ready=True),
            sc.Holding(3000.0, "real"),
            sc.Holding(-100.0, "lira"),
        ),
        (sc.LoanPath("loan", 10.0, tuple(10.0 - 0.5 * k for k in range(13)), "USD", 30.0),),
    )
    months_ = len(g.ends)
    flows = {"income": np.full((1, months_), 200.0), "investing": np.full((1, months_), -50.0)}
    r = sc.project(house, p, flows, np.full((1, months_), 50.0))
    assert house.worth == pytest.approx(1000 + 500 + 800 + 2000 + 3000 - 100 - 300)
    cash_lira = 1000 + np.cumsum(np.full(months_, 150.0))
    assert r.cash[0] == pytest.approx(cash_lira + 500 * p.fx("USD")[0])
    usd, gold, prices = p.fx("USD"), p.gold(), p.prices()
    expected = (
        cash_lira + 500 * usd + 800 * gold + 2000 * p.deposits() + 3000 * prices - 100
        - np.array([10.0 - 0.5 * k for k in range(13)]) * 30 * usd
        + prices * np.cumsum(50.0 / prices, axis=1)
    )
    assert r.worth == pytest.approx(expected)
    assert usd[1, 1] / usd[0, 1] == pytest.approx(1.5) and gold[1, 3] / gold[0, 3] == pytest.approx(0.8 * 1.5)
    assert r.real_worth == pytest.approx(r.worth / prices)
    assert r.start_cash == 1500 and r.start_worth == pytest.approx(house.worth)
    # savings: the cash, the holdings within reach in days and what was invested
    assert r.savings == pytest.approx(
        cash_lira + 500 * usd + 800 * gold + 2000 * p.deposits() + prices * np.cumsum(50.0 / prices, axis=1)
    )
    assert r.start_savings == house.savings == 1000 + 500 + 800 + 2000 and r.real_savings == pytest.approx(r.savings / prices)


# --------------------------------------------------------------------------- what matters most


def ishigami(u: np.ndarray, a: float = 7.0, b: float = 0.1) -> np.ndarray:
    x = -math.pi + 2 * math.pi * u
    return np.sin(x[:, 0]) + a * np.sin(x[:, 1]) ** 2 + b * x[:, 2] ** 4 * np.sin(x[:, 0])


def test_sobol_finds_the_shares_of_the_ishigami_function():
    # Ishigami and Homma (1990): S = (0.3139, 0.4424, 0), ST = (0.5576, 0.4424, 0.2437)
    found = sc.sobol(lambda u: 1000 + ishigami(u), ("x1", "x2", "x3"), n=4096, seed=1)[0]
    assert found.first == pytest.approx([0.3139, 0.4424, 0.0], abs=0.01)
    assert found.total == pytest.approx([0.5576, 0.4424, 0.2437], abs=0.01)
    rough = sc.sobol(lambda u: ishigami(u), ("x1", "x2", "x3"), n=1024, seed=2)[0]
    assert rough.first == pytest.approx([0.3139, 0.4424, 0.0], abs=0.04)
    for i in range(3):
        assert found.first_range[i, 0] <= found.first[i] <= found.first_range[i, 1]
    assert found.mean == pytest.approx(1003.5, abs=0.2) and found.n == 4096


def test_sobol_of_a_sum_is_the_share_of_each_term_s_variance_and_of_several_outcomes_each():
    found = sc.sobol(lambda u: np.stack([u[:, 0] + 2 * u[:, 1], np.full(len(u), 5.0)], axis=1), ("a", "b", "c"), 2048)
    assert found[0].first == pytest.approx([0.2, 0.8, 0.0], abs=0.03)
    assert found[0].total == pytest.approx([0.2, 0.8, 0.0], abs=0.03)
    assert not found[1].first.any() and not found[1].total.any()  # an outcome that does not vary


def test_the_sobol_sequence_puts_one_point_in_every_slice_and_its_polynomials_are_primitive():
    points = sc.sobol_points(1024, 13)
    for j in range(13):
        assert np.bincount((points[:, j] * 1024).astype(int), minlength=1024).max() == 1
        assert np.bincount((points[:256, j] * 256).astype(int), minlength=256).max() == 1
    pairs = [np.bincount((points[:, i] * 32).astype(int) * 32 + (points[:, j] * 32).astype(int), minlength=1024).max()
             for i in range(13) for j in range(i + 1, 13)]
    assert max(pairs) <= 2  # and two dimensions at a time nearly one point in every square
    shifted = sc.sobol_points(1024, 3, np.random.default_rng(5))
    assert np.bincount((shifted[:, 2] * 1024).astype(int), minlength=1024).max() == 1 and not np.array_equal(shifted, points[:, :3])

    def times_x(p: int, q: int, s: int) -> int:  # q·x modulo the polynomial p of degree s
        q <<= 1
        return q ^ p if q >> s & 1 else q

    for s, a, m in sc.SOBOL_DIRECTIONS:
        p = (1 << s) | (a << 1) | 1
        order, q = 1, times_x(p, 1, s)
        while q != 1:
            q, order = times_x(p, q, s), order + 1
        assert order == 2**s - 1  # x has the largest order there is: the polynomial is primitive
        assert all(v % 2 == 1 and v < 2 ** (k + 1) for k, v in enumerate(m))


def test_the_samples_of_sobol_mix_one_column_each():
    a, b, ab = sc.saltelli(8, 3, np.random.default_rng(0))
    assert np.array_equal(ab[1][:, 1], b[:, 1]) and np.array_equal(ab[1][:, [0, 2]], a[:, [0, 2]])


def test_a_quantile_of_a_sample_reads_between_its_values():
    assert fc.quantile_of([3.0, 1.0, 2.0], np.array([0.0, 0.25, 1.0])).tolist() == [1.0, 1.5, 3.0]
    assert fc.quantile_of([4.0], np.array([0.3])).tolist() == [4.0]
