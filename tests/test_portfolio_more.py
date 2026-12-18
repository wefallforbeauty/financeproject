"""The more parts of the portfolio reports (05b): returns in other units, holdings that are not held, a cap, other
estimates of the means, equal risk contribution and the share of the risk, trading costs and the robust test."""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal

import numpy as np
import pytest
from typer.testing import CliRunner

from financeproject.cli import app
from financeproject.core import portfolio as pf
from financeproject.errors import FinanceError
from financeproject.ledger.db import make_engine, session_scope
from financeproject.ledger.models import Commodity
from financeproject.prices import update
from financeproject.prices.store import load_pricebook, upsert_price
from financeproject.reports.investments import GOLD_UNIT, REAL
from financeproject.reports.portfolio import (
    LABELS,
    MORE_ORDER,
    ORDER,
    build_sample,
    candidate_assets,
    frontier_report,
    walk_report,
)
from tests.test_portfolio_reports import DAYS, END, FIRST, fill

D = Decimal


@pytest.fixture
def held(session):
    fill(session)
    return session


def add_fund(session, code="EXTRA.X", seed=9, drift=0.001, priced=True):
    """A fund the accounts do not hold, with a price every weekday."""
    session.add(Commodity(code=code, name=f"{code} (made up)", kind="fund", decimals=4, price_source="manual"))
    session.flush()
    if priced:
        rng, price = random.Random(seed), 5.0
        for d in DAYS:
            price *= 1 + rng.gauss(drift, 0.01)
            upsert_price(session, code, "TRY", d, D(f"{price:.5f}"), "test")


def add_gold(session):
    """Gold in dollars a gram, a price every day (it is quoted on weekends too), moving a little."""
    rng, price, day = random.Random(2), 100.0, FIRST
    while day <= END:
        price *= 1 + rng.gauss(0.0003, 0.008)
        upsert_price(session, "XAU_G", "USD", day, D(f"{price:.4f}"), "test")
        day += timedelta(days=1)


# --------------------------------------------------------------------------- units


def test_returns_are_measured_in_the_unit_and_cash_is_the_unit_itself(held):
    s = held
    plain = build_sample(s, end=END)
    dollars = build_sample(s, end=END, unit="USD")
    assert dollars.unit == "USD" and plain.unit == "TRY" and dollars.days == plain.days
    # cash is the unit: it earns nothing unless a rate is given, and the dollar, which does not move against it, is cash
    assert (dollars.rate_source, dollars.cash_now, dollars.rate_from) == ("unit", 0.0, None)
    assert dollars.cash == pytest.approx(np.zeros(len(dollars.cash))) and plain.rate_source == "bundled"
    assert dollars.cash_like == ("USD",) and dollars.codes == ("FUND.X", "MMF.X", "SHARE.X")
    # the lira money market fund is cash in lira and a holding in dollars: it moves with the exchange rate
    assert plain.cash_like == ("MMF.X",) and "MMF.X" not in plain.codes
    book = load_pricebook(s)
    usd = np.array([float(book.resolve("USD", d).value) for d in plain.days])
    for j, code in enumerate(dollars.codes):
        price = np.array([float(book.resolve(code, d).value) for d in plain.days]) / usd
        assert dollars.returns[:, j] == pytest.approx(price[1:] / price[:-1] - 1, abs=1e-12)
    assert dollars.excess[:, 1].std() > 0.002 and sum(dollars.weights) == pytest.approx(1)
    assert dollars.weights.tolist() != plain.weights.tolist()  # the dollar is out of the weighing, so the rest is worth more
    # a rate given is the unit's own rate
    given = build_sample(s, end=END, unit="USD", risk_free=4.0)
    assert (given.rate_source, given.cash_now) == ("given", pytest.approx(0.04)) and given.cash.sum() > 0
    # an unknown unit
    with pytest.raises(FinanceError, match="unit is one of: TRY, real TRY, USD, gold"):
        build_sample(s, end=END, unit="euro")
    with pytest.raises(FinanceError, match="unit is one of"):
        frontier_report(s, end=END, unit="euro")
    # the report: the returns are those in dollars above nothing, so a holding that rose in dollars has a positive return above cash
    report = frontier_report(s, end=END, draws=0, unit="USD")
    assert report.unit == "USD" and report.cash_grew == pytest.approx(0, abs=1e-12)
    assert [a.code for a in report.assets] == ["FUND.X", "MMF.X", "SHARE.X"] and report.sample.cash_like == ("USD",)
    assert all((a.excess > 0) == (a.grew > 0) for a in report.assets)
    assert report.portfolio(pf.MAX_SHARPE) is not None


def test_real_lira_needs_prices_of_goods_and_gold_needs_gold(held):
    s = held
    with pytest.raises(FinanceError, match=r"consumer prices \(CPI\), which real TRY needs"):
        build_sample(s, end=END, unit=REAL)
    with pytest.raises(FinanceError, match="prices of gold, which gold .g. needs"):
        build_sample(s, end=END, unit=GOLD_UNIT)
    update.load_bundled_cpi(s)
    add_gold(s)
    plain = build_sample(s, end=END)
    real = build_sample(s, end=END, unit=REAL)
    grams = build_sample(s, end=END, unit=GOLD_UNIT, also=["XAU_G"])
    assert real.unit == REAL and grams.unit == GOLD_UNIT
    # real lira: the cash is the purchasing power itself; prices rose, so every return is lower than in lira
    assert real.codes == ("FUND.X", "MMF.X", "SHARE.X", "USD") and (real.rate_source, real.cash_now) == ("unit", 0.0)
    assert real.cash.sum() == 0 and real.returns.sum() < plain.returns.sum() and real.cash_like == ()
    book = load_pricebook(s)
    from financeproject.reports.portfolio import load_market_data, unit_factors

    factors = unit_factors(load_market_data(s), plain.days, REAL)
    prices = np.array([float(book.resolve("FUND.X", d).value) for d in plain.days]) * factors
    assert real.returns[:, real.codes.index("FUND.X")] == pytest.approx(prices[1:] / prices[:-1] - 1, abs=1e-12)
    # grams of gold: gold, a holding looked at (not held), is the unit itself and so is cash
    assert grams.cash_like == ("XAU_G",) and "XAU_G" not in grams.codes and grams.candidates == ()
    gold = np.array([float(book.resolve("XAU_G", d).value) for d in plain.days])  # lira a gram: the book chains through the dollar
    in_gold = np.array([float(book.resolve("FUND.X", d).value) for d in plain.days]) / gold
    assert grams.returns[:, grams.codes.index("FUND.X")] == pytest.approx(in_gold[1:] / in_gold[:-1] - 1, rel=1e-9, abs=1e-12)
    # in dollars gold is a holding like another
    in_dollars = build_sample(s, end=END, unit="USD", also=["XAU_G"])
    assert "XAU_G" in in_dollars.codes and in_dollars.candidates == ("XAU_G",)
    assert isinstance(real.cpi_extrapolated, bool) and not grams.cpi_extrapolated
    report = frontier_report(s, end=END, draws=0, unit=REAL)
    assert report.unit == REAL and len(report.frontier) > 5
    assert walk_report(s, end=END, window=26, step=4, unit=GOLD_UNIT, robust_draws=0).unit == GOLD_UNIT


# --------------------------------------------------------------------------- holdings that are not held


def test_a_holding_that_is_not_held_is_weighed_with_a_weight_of_zero(held):
    s = held
    add_fund(s)
    add_fund(s, "UNPRICED.X", priced=False)
    found = candidate_assets(s, on=END)
    assert [c.code for c in found] == ["EXTRA.X"]  # XAU_G, EUR and UNPRICED.X have no prices; the rest is held
    assert found[0].kind == "fund" and found[0].name == "EXTRA.X (made up)"
    plain = build_sample(s, end=END)
    sample = build_sample(s, end=END, also=["extra.x", "EXTRA.X", "USD"])  # lower case, twice, and one that is held
    assert sample.codes == ("EXTRA.X", "FUND.X", "SHARE.X", "USD") and sample.candidates == ("EXTRA.X",)
    assert sample.weights[0] == 0.0 and sample.weights[1:] == pytest.approx(plain.weights) and sample.values["EXTRA.X"] == 0.0
    assert plain.candidates == ()
    report = frontier_report(s, end=END, draws=10, also=["EXTRA.X"])
    extra = report.assets[0]
    assert extra.code == "EXTRA.X" and extra.candidate and extra.weight == 0 and extra.value == 0
    assert not any(a.candidate for a in report.assets[1:])
    assert report.portfolio("now").weights[0] == 0.0 and report.portfolio(pf.EQUAL).weights == pytest.approx([0.25] * 4)
    assert sorted(report.order) == sorted(sample.codes)
    # it takes part in the out-of-sample test too, and what is held now does not change
    walk = walk_report(s, end=END, window=26, step=4, also=["EXTRA.X"], robust_draws=0)
    assert walk.sample.candidates == ("EXTRA.X",) and len(walk.lines[0].weights) == 4 and walk.lines[0].weights[0] == 0.0
    with pytest.raises(FinanceError, match="Unknown commodity NOPE.X: add it with 'finance commodity add'"):
        build_sample(s, end=END, also=["NOPE.X"])
    with pytest.raises(FinanceError, match="No price of UNPRICED.X"):
        build_sample(s, end=END, also=["UNPRICED.X"])
    with pytest.raises(FinanceError, match="TRY is cash"):
        build_sample(s, end=END, also=["TRY"])


# --------------------------------------------------------------------------- a cap


def test_a_cap_limits_least_risk_the_best_ratio_and_the_frontier(held):
    s = held
    add_fund(s)
    free = frontier_report(s, end=END, draws=0, also=["EXTRA.X"])
    capped = frontier_report(s, end=END, draws=0, also=["EXTRA.X"], cap=0.4)
    assert free.cap is None and capped.cap == 0.4
    for key in (pf.MIN_VARIANCE, pf.MAX_SHARPE):
        line = capped.portfolio(key)
        if line is not None:
            assert max(line.weights) <= 0.4 + 1e-12 and sum(line.weights) == pytest.approx(1)
    least, least_free = capped.portfolio(pf.MIN_VARIANCE), free.portfolio(pf.MIN_VARIANCE)
    assert least.volatility >= least_free.volatility - 1e-12  # a cap can only cost
    assert max(least_free.weights) > 0.4  # which makes the test meaningful: the cap binds
    assert capped.frontier[0] == pytest.approx((least.volatility, least.excess))
    assert capped.frontier[-1][1] <= free.frontier[-1][1] + 1e-12 and max(capped.frontier[-1][1], 0) > 0
    # equal weights, what is held now and the other rules are not capped; one over the cap is named
    assert capped.portfolio("now").weights == free.portfolio("now").weights
    assert {k for k, _ in capped.over_cap} <= {pf.HRP, pf.ERC} and all(w > 0.4 for _, w in capped.over_cap)
    assert free.over_cap == []
    # no cap at 100 %; a cap that cannot hold everything is refused in plain words
    assert frontier_report(s, end=END, draws=0, also=["EXTRA.X"], cap=1.0).portfolio(pf.MIN_VARIANCE).weights == pytest.approx(least_free.weights)
    with pytest.raises(FinanceError, match=r"A cap of 20.0 % per holding cannot hold everything in 4 holdings: it must be at least 25.0 %"):
        frontier_report(s, end=END, cap=0.2, also=["EXTRA.X"])
    with pytest.raises(FinanceError, match="cap is a share"):
        frontier_report(s, end=END, cap=0.0)
    with pytest.raises(FinanceError, match="cap is a share"):
        walk_report(s, end=END, cap=1.5)
    # the tightest cap holds equal weights
    tight = frontier_report(s, end=END, draws=0, also=["EXTRA.X"], cap=0.25)
    assert tight.portfolio(pf.MIN_VARIANCE).weights == pytest.approx([0.25] * 4)
    # out of sample: the weights chosen last respect it
    walk = walk_report(s, end=END, window=26, step=4, also=["EXTRA.X"], cap=0.4, robust_draws=0)
    assert walk.cap == 0.4
    for line in walk.lines:
        if line.key in (pf.MIN_VARIANCE, pf.MAX_SHARPE):
            assert max(line.weights) <= 0.4 + 1e-12


# --------------------------------------------------------------------------- other estimates of the means


def test_the_means_can_be_shrunk_or_blended_with_what_is_held(held):
    s = held
    add_fund(s)
    plain = frontier_report(s, end=END, draws=0, also=["EXTRA.X"])
    assert plain.returns == pf.SAMPLE_MEANS and plain.returns_shrink is None
    assert all(a.expected == pytest.approx(a.excess) for a in plain.assets)
    stein = frontier_report(s, end=END, draws=0, also=["EXTRA.X"], returns=pf.BAYES_STEIN)
    assert 0 < stein.returns_shrink < 1 and stein.returns == pf.BAYES_STEIN
    sample = stein.sample
    mean = sample.excess.mean(axis=0)
    shrunk, factor = pf.bayes_stein(mean, pf.sample_covariance(sample.excess), len(sample.excess))
    assert stein.returns_shrink == pytest.approx(factor)
    assert [a.expected for a in stein.assets] == pytest.approx(list(shrunk * 52))
    assert [a.excess for a in stein.assets] == pytest.approx(list(mean * 52))  # the window's own means stay as they were
    spread = lambda values: max(values) - min(values)  # noqa: E731
    assert spread([a.expected for a in stein.assets]) < spread([a.excess for a in stein.assets])
    # the portfolios and the frontier are described with the means they were chosen from
    expected = np.array([a.expected for a in stein.assets]) / 52
    for line in stein.portfolios:
        assert line.excess == pytest.approx(float(expected @ np.array(line.weights)) * 52)
    litterman = frontier_report(s, end=END, draws=0, also=["EXTRA.X"], returns=pf.BLACK_LITTERMAN)
    assert litterman.returns_shrink is None
    cov = pf.covariance(sample.excess)
    blend = pf.black_litterman(mean, cov, sample.weights, len(sample.excess))
    assert [a.expected for a in litterman.assets] == pytest.approx(list(blend * 52))
    # the best ratio is chosen from them: same weights as choosing from those means by hand
    chosen = litterman.portfolio(pf.MAX_SHARPE)
    by_hand = pf.max_sharpe(blend, cov)
    assert (chosen is None) == (by_hand is None)
    if chosen is not None:
        assert chosen.weights == pytest.approx(list(by_hand))
    with pytest.raises(FinanceError, match="estimated one of these ways: sample, bayes_stein, black_litterman"):
        frontier_report(s, end=END, returns="tea leaves")
    walk = walk_report(s, end=END, window=26, step=4, returns=pf.BAYES_STEIN, robust_draws=0)
    assert walk.returns == pf.BAYES_STEIN
    assert walk.lines[3].grew != walk_report(s, end=END, window=26, step=4, robust_draws=0).lines[3].grew  # other means, other choices


# --------------------------------------------------------------------------- equal risk contribution and the share of the risk


def test_equal_risk_contribution_and_the_share_of_each_portfolio_s_risk(held):
    s = held
    add_fund(s)
    report = frontier_report(s, end=END, draws=30, also=["EXTRA.X"])
    n = len(report.assets)
    assert report.erc.key == pf.ERC and report.portfolio(pf.ERC) is report.erc and pf.ERC not in {p.key for p in report.portfolios}
    assert report.contributions[pf.ERC] == pytest.approx([1 / n] * n, abs=1e-8)
    assert set(report.contributions) == {p.key for p in report.portfolios} | {pf.ERC}
    cov = pf.covariance(report.sample.excess)
    for key, shares in report.contributions.items():
        weights = np.array(report.portfolio(key).weights)
        assert sum(shares) == pytest.approx(1.0) and shares == pytest.approx(list(pf.risk_contributions(weights, cov)))
    assert report.contributions[pf.EQUAL] != pytest.approx([1 / n] * n)  # equal weights are not equal risks
    assert report.erc.low is not None and all(lo <= hi for lo, hi in zip(report.erc.low, report.erc.high))
    # a holding that is all of a portfolio brings all of its risk
    assert LABELS[pf.ERC] == "Equal risk contribution" and MORE_ORDER == (pf.ERC,) and pf.ERC not in ORDER
    assert frontier_report(s, end=END, draws=0).erc.low is None


# --------------------------------------------------------------------------- costs and the robust test


def test_trading_costs_come_off_the_returns_and_cost_nothing_when_there_are_none(held):
    s = held
    free = walk_report(s, end=END, window=26, step=4, robust_draws=0)
    zero = walk_report(s, end=END, window=26, step=4, cost=0.0, robust_draws=0)
    paid = walk_report(s, end=END, window=26, step=4, cost=0.01, robust_draws=0)
    assert [line_.grew for line_ in free.lines] == [line_.grew for line_ in zero.lines] and all(line_.fees == 0 for line_ in free.lines)
    assert free.cost == 0 and paid.cost == 0.01
    for gross, net in zip(free.lines, paid.lines):
        assert net.key == gross.key and net.turnover == pytest.approx(gross.turnover) and net.weights == pytest.approx(gross.weights)
        if gross.turnover > 0:
            assert net.grew < gross.grew and net.fees > 0
    # what is paid a year is about 2 × cost × turnover × rebalancings a year (here every 4 weeks)
    for line in paid.lines:
        assert line.fees == pytest.approx(2 * 0.01 * line.turnover * 13, rel=0.25)
    # equal weights drift between rebalancings and trade them back: they pay too
    assert paid.lines[1].key == pf.EQUAL and paid.lines[1].fees > 0
    with pytest.raises(FinanceError, match="cost of trading is a share"):
        walk_report(s, end=END, cost=-0.1)
    with pytest.raises(FinanceError, match="cost of trading is a share"):
        walk_report(s, end=END, cost=1.0)


def test_the_robust_test_and_the_equal_risk_contribution_line_out_of_sample(held):
    s = held
    report = walk_report(s, end=END, window=26, step=4, robust_draws=400)
    assert [line_.key for line_ in report.lines] == list(ORDER) and [line_.key for line_ in report.extra] == [pf.ERC]
    erc = report.extra[0]
    assert sum(erc.weights) == pytest.approx(1) and erc.turnover >= 0 and len(erc.ahead) == len(report.days) and erc.ahead[0] == 0
    for line in (*report.lines, *report.extra):
        if line.key == pf.EQUAL:
            assert line.p_value is None and line.robust_p is None
        else:
            assert line.robust_p is None or 0 < line.robust_p <= 1
            if line.p_value is not None:
                assert line.robust_p is not None
    # the p-value is the function's, on the same excess returns
    sample = report.sample
    cash = sample.cash[report.window :]
    off = walk_report(s, end=END, window=26, step=4, robust_draws=0)
    assert all(line_.robust_p is None for line_ in (*off.lines, *off.extra)) and all(a.p_value == b.p_value for a, b in zip(report.lines, off.lines))
    assert cash.shape == (report.tested,)


# --------------------------------------------------------------------------- commands


def test_the_commands_with_the_more_options(tmp_path):
    db = tmp_path / "ledger.sqlite"
    runner = CliRunner(env={"COLUMNS": "240"})

    def run(*args):
        return runner.invoke(app, ["-d", str(db), *args])

    assert run("init").exit_code == 0
    engine = make_engine(db)
    with session_scope(engine) as s:
        fill(s)
        add_fund(s)
    engine.dispose()
    base = ("--end", END.isoformat())
    out = run("frontier", *base, "--draws", "10", "--more", "--max-weight", "45", "--unit", "usd", "--also", "extra.x",
              "--expected-returns", "bayes-stein")
    assert out.exit_code == 0, out.output
    for text in ("Measured in USD", "EXTRA.X (not held)", "At most 45 % in any holding", "Bayes-Stein", "Expected above cash",
                 "More", "Equal risk contribution", "Share of the portfolio's risk from", "its range", "negative one"):
        assert text in out.output, text
    plain = run("frontier", *base, "--draws", "10")
    assert plain.exit_code == 0 and "Measured in" not in plain.output and "Equal risk contribution" not in plain.output
    assert "Expected above cash" not in plain.output and "(not held)" not in plain.output
    out = run("backtest", *base, "--window", "26", "--more", "--cost", "0.5", "--max-weight", "50", "--expected-returns", "black-litterman",
              "--also", "EXTRA.X")
    assert out.exit_code == 0, out.output
    for text in ("Costs: 0.50 % of every amount", "Black-Litterman", "Equal risk contribution", "p (robust)", "Costs a year", "Ledoit and Wolf"):
        assert text in out.output, text
    plain = run("backtest", *base, "--window", "26")
    assert plain.exit_code == 0 and "Costs:" not in plain.output and "p (robust)" not in plain.output
    for bad in (("frontier", "--unit", "euro"), ("frontier", "--expected-returns", "tea"), ("frontier", "--max-weight", "5"),
                ("frontier", "--max-weight", "x"), ("backtest", *base, "--cost", "100"), ("frontier", "--also", "NOPE.X")):
        out = run(*bad)
        assert out.exit_code != 0 and "Traceback" not in out.output, bad
    assert "gold" in run("frontier", "--unit", "nonsense").output  # the message lists the units
