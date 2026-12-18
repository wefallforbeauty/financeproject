"""Portfolio theory on the holdings: the efficient portfolios, how fragile they are, and how they did out of sample.

**The assets** are what the investment accounts hold today (``reports.investments``),
each with the price history the ledger has for it, whether or not it was held
then. Prices are sampled at the last market day of every week (the default),
day or month; a fund's price is published a day late and markets close at
different hours, which blurs daily returns of different assets more than
weekly ones. Share prices are followed through every split the price source
reported or the ledger recorded.

**Returns are in excess of cash**: each period's return minus what Turkish
lira earned at the TCMB policy rate over the same days (``core.rates``), or at
a rate given. A holding that barely moves against cash (a money market fund)
counts as cash and is left out: its ratio of return to risk would divide by
almost nothing.

**The more parts** (05b) are options and extra results, shown under "more" in the interface: the same
reports measured in dollars, grams of gold or real lira (cash is then that unit itself, earning nothing unless a
rate is given); holdings the ledger knows but the accounts do not hold, looked at as candidates; a cap on every holding; other estimates of
the means for the best ratio (Bayes–Stein, Black–Litterman); the equal risk contribution portfolio and the share
of each portfolio's risk that every holding brings; trading costs and a test of the Sharpe ratios that allows
for autocorrelation and heavy tails, out of sample.

Everything here describes the past of a short sample. It is not advice.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject.core import portfolio as pf
from financeproject.core.kinds import ASSET
from financeproject.core.rates import RateSteps, constant, effective_annual
from financeproject.core.valuation import value_positions
from financeproject.errors import FinanceError
from financeproject.ledger.models import Commodity
from financeproject.ledger.queries import positions_at
from financeproject.prices.store import load_rates, stored_splits
from financeproject.reports.context import MarketData, load_market_data
from financeproject.reports.investments import (
    REAL,
    UNITS,
    portfolio_accounts,
    recorded_splits,
    unit_rates,
)

DAILY, WEEKLY, MONTHLY = "daily", "weekly", "monthly"
PERIODS = {DAILY: 252, WEEKLY: 52, MONTHLY: 12}
"""Periods a year."""
WINDOWS = {DAILY: 250, WEEKLY: 52, MONTHLY: 36}
"""Periods behind each choice in the out-of-sample test, by default."""
STEPS = {DAILY: 21, WEEKLY: 4, MONTHLY: 1}
"""Periods between rebalancings: about a month."""
MIN_PERIODS = 20
CASH_LIKE = 0.005
"""Yearly volatility against cash under which a holding counts as cash."""
SHORTER = 31
"""Days by which the prices must begin after the day asked for before the report says the window is shorter."""
SPARSE = 1 / 3
"""A holding without a new price in more than this share of the periods is left out."""
JUMP = (-0.45, 0.9)
"""A return of one period outside this range looks like a split nobody recorded."""
YEARS = 3
Z90 = 1.645
NOW = "now"
MAX_SHARPE = pf.MAX_SHARPE
ORDER = (NOW, pf.EQUAL, pf.MIN_VARIANCE, pf.MAX_SHARPE, pf.HRP)
MORE_ORDER = (pf.ERC,)
"""The portfolios of the "more" parts, after those of ``ORDER``."""
LABELS = {
    NOW: "What you hold now",
    pf.EQUAL: "Equal weights (1/N)",
    pf.MIN_VARIANCE: "Least risk",
    pf.MAX_SHARPE: "Best return for its risk",
    pf.HRP: "Hierarchical risk parity",
    pf.ERC: "Equal risk contribution",
}
"""How the reports name the portfolios."""
TRY_UNIT = "TRY"
UNIT_CASH = "unit"
"""The source of the cash rate when the unit is not lira: the unit itself, which earns nothing."""
MEANS_LABELS = {
    pf.SAMPLE_MEANS: "The window's own means",
    pf.BAYES_STEIN: "Shrunk towards a common value (Bayes-Stein)",
    pf.BLACK_LITTERMAN: "Blended with what you hold now (Black-Litterman)",
}
"""How the ways to estimate the expected returns are named."""


@dataclass(frozen=True)
class Sample:
    """The returns the reports work on."""

    codes: tuple[str, ...]
    days: list[date]
    """The sampling days; one more than the returns."""
    returns: np.ndarray
    """``T × N`` simple returns in TRY."""
    cash: np.ndarray
    """What cash earned in each period."""
    weights: np.ndarray
    """Today's shares of the assets in their total value."""
    values: dict[str, float]
    frequency: str
    accounts: tuple[str, ...]
    rate_source: str
    """``given`` (by hand), ``unit`` (the unit itself, in dollars, gold or real lira), ``bundled`` or the policy rate."""
    cash_now: float
    """What cash earns a year at the rate of the last day (compounded)."""
    rate_from: date | None
    """The day the rate in force took effect (``None`` for a rate given and for cash in another unit)."""
    cash_like: tuple[str, ...] = ()
    unpriced: tuple[str, ...] = ()
    sparse: tuple[str, ...] = ()
    """Holdings left out because too many periods passed without a new price."""
    limited_by: str | None = None
    """The asset whose prices start last."""
    jumps: tuple[tuple[str, date, float], ...] = ()
    unit: str = TRY_UNIT
    """What the returns are measured in. In dollars, gold or real lira cash is the unit itself."""
    candidates: tuple[str, ...] = ()
    """Holdings that are looked at without being held (their weight now is zero)."""
    cpi_extrapolated: bool = False
    """The unit is real lira and the period ends after the last published CPI month."""

    @property
    def periods(self) -> int:
        return PERIODS[self.frequency]

    @property
    def excess(self) -> np.ndarray:
        return self.returns - self.cash[:, None]

    @property
    def start(self) -> date:
        return self.days[0]

    @property
    def end(self) -> date:
        return self.days[-1]


def all_splits(session: Session, code: str) -> list[tuple[date, float]]:
    """The splits of ``code``: those its price source reported, and those recorded in the ledger
    that are not within a week of one of them."""
    known = stored_splits(session, code)
    for on, ratio in recorded_splits(session, code):
        if not any(abs((on - other).days) <= 7 for other, _ in known):
            known.append((on, ratio))
    return sorted(known)


def sampling_days(market: MarketData, codes: list[str], start: date, end: date, frequency: str) -> list[date]:
    """The last market day of every week or month from ``start`` to ``end`` (every market day for daily).

    A market day is one on which most of the holdings have a quote: gold is quoted on weekends and
    on local holidays too, when nothing else moves. Holdings quoted far less often than the others
    (a price typed in now and then) have no say in it."""
    own = {code: [d for d in market.book.dates(code) if start <= d <= end] for code in codes}
    most = max(len(days) for days in own.values())
    often = [code for code in codes if len(own[code]) * 3 >= most]
    quoted = Counter(d for code in often for d in own[code])
    chosen = sorted(d for d, count in quoted.items() if count > len(often) / 2)
    if frequency == DAILY:
        return chosen
    last: dict[tuple[int, int], date] = {}
    for d in chosen:
        key = tuple(d.isocalendar()[:2]) if frequency == WEEKLY else (d.year, d.month)
        last[key] = d
    return sorted(last.values())


def current_values(session: Session, market: MarketData, accounts, on: date) -> tuple[dict[str, float], list[str]]:
    """The TRY value of each commodity the accounts hold on ``on`` (not the lira itself), and those without a price."""
    ids = {a.id for a in accounts}
    values: dict[str, float] = defaultdict(float)
    unpriced: set[str] = set()
    for v in value_positions(positions_at(session, on, types=(ASSET,)), market.book, on):
        p = v.position
        if p.account_id not in ids or p.commodity == market.book.base or p.quantity <= 0:
            continue
        if v.value is None:
            unpriced.add(p.commodity)
        else:
            values[p.commodity] += float(v.value)
    return {c: v for c, v in values.items() if v > 0}, sorted(unpriced)


def _first_priced(market: MarketData, code: str) -> date:
    """The first day ``code`` has a price in TRY (gold needs the dollar's as well)."""
    for d in market.book.dates(code):
        if market.book.resolve(code, d) is not None:
            return d
    raise FinanceError(f"No price of {code}: get prices with 'finance price update'.")


def check_options(unit: str, cap: float | None, returns: str, cost: float = 0.0) -> None:
    """The options of the more parts, refused in plain words when they make no sense."""
    if unit not in UNITS:
        raise FinanceError(f"The unit is one of: {', '.join(UNITS)}.")
    if returns not in pf.RETURN_ESTIMATORS:
        raise FinanceError(f"The expected returns are estimated one of these ways: {', '.join(pf.RETURN_ESTIMATORS)}.")
    if cap is not None and not 0 < cap <= 1:
        raise FinanceError("The cap is a share of the portfolio, above 0 and up to 100 %.")
    if not 0 <= cost < 1:
        raise FinanceError("The cost of trading is a share of what is bought and sold, from 0 up to 100 %.")


def check_cap(cap: float | None, n: int) -> None:
    if cap is not None and cap * n < 1 - 1e-9:
        raise FinanceError(
            f"A cap of {cap * 100:.1f} % per holding cannot hold everything in {n} holdings: it must be at least "
            f"{100 / n:.1f} %."
        )


def unit_factors(market: MarketData, days: list[date], unit: str) -> np.ndarray | None:
    """What turns an amount of lira on each day into ``unit`` (``None`` for the lira itself)."""
    if unit == TRY_UNIT:
        return None
    rates = unit_rates(market, days)[unit]
    if rates is None:
        what = "consumer prices (CPI)" if unit == REAL else "prices of the dollar" if unit == "USD" else "prices of gold"
        raise FinanceError(
            f"Not every day of the window has {what}, which {unit} needs. Get them with 'finance price update', "
            "or choose another unit."
        )
    return np.array([rates[d] for d in days])


@dataclass(frozen=True)
class Candidate:
    """A commodity the ledger knows and prices but the accounts do not hold."""

    code: str
    name: str
    kind: str


def candidate_assets(
    session: Session, paths: list[str] | None = None, market: MarketData | None = None, on: date | None = None
) -> list[Candidate]:
    """The commodities with prices that the accounts do not hold now: what could be looked at besides the holdings."""
    market = market or load_market_data(session)
    on = on or date.today()
    held, _ = current_values(session, market, portfolio_accounts(session, paths), on)
    out = []
    for c in session.scalars(select(Commodity).order_by(Commodity.code)):
        if c.code != market.book.base and c.code not in held and market.book.resolve(c.code, on) is not None:
            out.append(Candidate(c.code, c.name, c.kind))
    return out


def build_sample(
    session: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    paths: list[str] | None = None,
    frequency: str = WEEKLY,
    risk_free: float | None = None,
    market: MarketData | None = None,
    years: int = YEARS,
    unit: str = TRY_UNIT,
    also: Sequence[str] = (),
) -> Sample:
    """The holdings' returns from ``start`` (default: as far back as every holding has prices, at most
    ``years`` years) to ``end``. ``risk_free`` is a yearly rate in per cent that replaces the policy rate.

    ``unit`` is what returns are measured in (TRY, real TRY, USD, grams of gold). In lira cash is lira at the policy
    rate; in another unit cash is that unit itself, which earns nothing unless ``risk_free`` gives a rate, and the
    holdings that do not move against it (dollars in dollars) count as cash. Lira cash valued in the unit would
    move with it, and the returns above it would hardly depend on the unit at all (a lira return above lira cash,
    times the unit's own change). ``also`` lists commodities that are not held and are looked at all the same:
    they take part with a weight of zero now."""
    if frequency not in PERIODS:
        raise FinanceError(f"The frequency is one of: {', '.join(PERIODS)}.")
    check_options(unit, None, pf.SAMPLE_MEANS)
    market = market or load_market_data(session)
    end = end or date.today()
    accounts = portfolio_accounts(session, paths)
    values, unpriced = current_values(session, market, accounts, end)
    extra = tuple(dict.fromkeys(code.strip().upper() for code in also if code.strip()))
    for code in extra:
        if code == market.book.base:
            raise FinanceError(f"{code} is cash, not something to hold and weigh.")
        if code not in values:
            if session.get(Commodity, code) is None:
                raise FinanceError(
                    f"Unknown commodity {code}: add it with 'finance commodity add' and get its prices with "
                    "'finance price update'."
                )
            values[code] = 0.0
    candidates = tuple(c for c in extra if values[c] == 0.0)
    codes = sorted(values)
    if len(codes) < 2:
        raise FinanceError("Portfolio theory needs at least two holdings with prices; these accounts hold fewer.")
    firsts = {c: _first_priced(market, c) for c in codes}
    limited_by = max(codes, key=lambda c: firsts[c])
    earliest = max(firsts.values())
    floor = start or date(end.year - years, end.month, min(end.day, 28))
    days = sampling_days(market, codes, max(earliest, floor), end, frequency)
    if len(days) < MIN_PERIODS + 1:
        raise FinanceError(
            f"Only {max(len(days) - 1, 0)} {frequency} returns since {max(earliest, floor)}, when the prices of "
            f"{limited_by} begin; at least {MIN_PERIODS} are needed. Get older prices with "
            "'finance price update --start YYYY-MM-DD', or choose another --frequency."
        )
    prices = np.empty((len(days), len(codes)))
    quiet = dict.fromkeys(codes, 0)  # periods that passed without a new price
    for j, code in enumerate(codes):
        splits = all_splits(session, code)
        for i, d in enumerate(days):
            found = market.book.resolve(code, d)
            p = float(found.value)
            for on, ratio in splits:
                if on > d:
                    p /= ratio
            prices[i, j] = p
            if i and found.as_of <= days[i - 1]:
                quiet[code] += 1
    if (prices <= 0).any():
        raise FinanceError(f"{codes[int(np.argmax((prices <= 0).any(axis=0)))]} has a price of zero; correct it with 'finance price add'.")
    factors = unit_factors(market, days, unit)
    in_unit = prices if factors is None else prices * factors[:, None]
    returns = in_unit[1:] / in_unit[:-1] - 1
    # a holding priced now and then would look calm, even like cash: it is left out, and said so
    sparse = tuple(c for c in codes if quiet[c] > (len(days) - 1) * SPARSE)
    if risk_free is not None:
        if risk_free <= -100:
            raise FinanceError("The risk-free rate must be above −100 %.")
        rates, source, rate_from = constant(risk_free), "given", None
        cash_now = risk_free / 100
    elif unit != TRY_UNIT:
        rates, source, rate_from, cash_now = constant(0.0), UNIT_CASH, None, 0.0
    else:
        rates, source = load_rates(session)
        if not rates or rates.first > days[0]:
            raise FinanceError("No policy rate that far back; give a rate with --risk-free.")
        rate_from, rate = rates.last()
        cash_now = effective_annual(rate)
    cash = np.array(rates.period_returns(days))
    volatility = (returns - cash[:, None]).std(axis=0, ddof=1) * math.sqrt(PERIODS[frequency])
    usable = [j for j in range(len(codes)) if codes[j] not in sparse]
    keep = [j for j in usable if volatility[j] >= CASH_LIKE]
    cash_like = tuple(codes[j] for j in usable if volatility[j] < CASH_LIKE)
    if len(keep) < 2:
        raise FinanceError(
            "Fewer than two holdings move against cash"
            + (f" ({', '.join(cash_like)} count as cash)" if cash_like else "")
            + (f" ({', '.join(sparse)}: too few prices for {frequency} returns)" if sparse else "")
            + "; there is nothing to weigh against each other."
        )
    jumps = tuple(
        (codes[j], days[i + 1], float(returns[i, j]))
        for i, j in zip(*np.nonzero((returns < JUMP[0]) | (returns > JUMP[1])))
        if j in keep
    )
    kept = tuple(codes[j] for j in keep)
    worth = np.array([values[c] for c in kept])
    if worth.sum() <= 0:
        raise FinanceError("What the accounts hold moves like cash; there is nothing to weigh the others against.")
    return Sample(
        kept, days, returns[:, keep], cash, worth / worth.sum(), {c: values[c] for c in kept}, frequency,
        tuple(a.path for a in accounts), source, cash_now, rate_from, cash_like, tuple(unpriced),
        sparse, limited_by if (firsts[limited_by] - floor).days > SHORTER else None, jumps,
        unit, tuple(c for c in candidates if c in kept),
        unit == REAL and market.deflator is not None and market.deflator.is_extrapolated(days[-1]),
    )


# --------------------------------------------------------------------------- the efficient portfolios


@dataclass(frozen=True)
class AssetLine:
    code: str
    weight: float
    value: float
    grew: float
    """What it returned a year over the window (compounded)."""
    excess: float
    """Mean return above cash, a year."""
    low: float
    high: float
    """The 90 % range of that mean."""
    volatility: float
    sharpe: float | None
    expected: float | None = None
    """The mean above cash, a year, that the portfolios were chosen with (it differs from ``excess`` when the
    means are estimated by Bayes–Stein or Black–Litterman)."""
    candidate: bool = False
    """Not held: looked at because it was asked for."""


@dataclass(frozen=True)
class PortfolioLine:
    key: str
    weights: list[float]
    excess: float
    volatility: float
    sharpe: float | None
    low: list[float] | None = None
    high: list[float] | None = None
    """The 5th and 95th percentile of each weight over the resampled histories."""
    average: list[float] | None = None


@dataclass(frozen=True)
class FrontierReport:
    sample: Sample
    method: str
    shrinkage: float | None
    assets: list[AssetLine]
    portfolios: list[PortfolioLine]
    frontier: list[tuple[float, float]]
    """(volatility, return above cash) a year along the efficient frontier."""
    cash_grew: float
    """What cash returned a year over the window."""
    draws: int
    order: list[str] = field(default_factory=list)
    """The assets as the tree of hierarchical risk parity orders them."""
    cap: float | None = None
    """The largest share any holding may have in least risk, the best ratio and along the frontier."""
    returns: str = pf.SAMPLE_MEANS
    """How the means the best ratio is chosen from were estimated."""
    returns_shrink: float | None = None
    """For Bayes–Stein: how far the means were moved towards the common value (0–1)."""
    erc: PortfolioLine | None = None
    """The equal risk contribution portfolio (a "more" part)."""
    contributions: dict[str, list[float]] = field(default_factory=dict)
    """For each portfolio (and ``erc``), the share of its risk each holding brings."""
    over_cap: list[tuple[str, float]] = field(default_factory=list)
    """Portfolios the cap does not apply to (hierarchical risk parity, equal risk contribution) whose largest weight is above it."""

    @property
    def unit(self) -> str:
        return self.sample.unit

    def portfolio(self, key: str) -> PortfolioLine | None:
        if key == pf.ERC:
            return self.erc
        return next((p for p in self.portfolios if p.key == key), None)


def _settled(compute):
    """Run the optimizers; say it plainly in the rare case that they cannot work on these returns."""
    try:
        return compute()
    except (ArithmeticError, ValueError, np.linalg.LinAlgError) as exc:
        raise FinanceError(f"The portfolios cannot be computed from these returns ({exc}); try another frequency or window.") from exc


def _annual_growth(total: float, days: int) -> float:
    return (1 + total) ** (365 / days) - 1 if days > 0 and total > -1 else 0.0


def frontier_report(
    session: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    paths: list[str] | None = None,
    frequency: str = WEEKLY,
    risk_free: float | None = None,
    method: str = pf.SHRUNK,
    draws: int = 200,
    market: MarketData | None = None,
    unit: str = TRY_UNIT,
    cap: float | None = None,
    returns: str = pf.SAMPLE_MEANS,
    also: Sequence[str] = (),
) -> FrontierReport:
    """The efficient portfolios of the holdings.

    The more parts: ``unit`` (what the returns are measured in), ``cap`` (the most any holding may have, as a
    fraction, in least risk, the best ratio and the frontier), ``returns`` (how the means are estimated for the
    best ratio) and ``also`` (commodities that are not held but are weighed all the same)."""
    if method not in pf.COVARIANCES:
        raise FinanceError(f"The covariance is one of: {', '.join(pf.COVARIANCES)}.")
    check_options(unit, cap, returns)
    sample = build_sample(
        session, start=start, end=end, paths=paths, frequency=frequency, risk_free=risk_free, market=market, unit=unit, also=also,
    )
    excess, periods = sample.excess, sample.periods
    t, n = excess.shape
    check_cap(cap, n)
    cap = None if cap is not None and cap >= 1 else cap
    mean = excess.mean(axis=0)
    cov = pf.covariance(excess, method)
    expected = pf.expected_returns(excess, cov, returns, sample.weights)
    shrink = pf.bayes_stein(mean, pf.sample_covariance(excess), t)[1] if returns == pf.BAYES_STEIN else None
    span = (sample.end - sample.start).days
    sd = np.sqrt(np.diag(pf.sample_covariance(excess)))  # for the error of the mean
    risk = np.sqrt(np.diag(cov))  # the volatility the portfolios are built on, so that all of one holding is that holding
    assets = []
    for j, code in enumerate(sample.codes):
        se = sd[j] / math.sqrt(t)
        total = float(np.prod(1 + sample.returns[:, j]) - 1)
        assets.append(AssetLine(
            code, float(sample.weights[j]), sample.values[code], _annual_growth(total, span), float(mean[j] * periods),
            float((mean[j] - Z90 * se) * periods), float((mean[j] + Z90 * se) * periods), float(risk[j] * math.sqrt(periods)),
            float(mean[j] / risk[j] * math.sqrt(periods)) if risk[j] > 0 else None,
            float(expected[j] * periods), code in sample.candidates,
        ))

    def line(key: str, w: np.ndarray, spread: pf.Resampled | None = None) -> PortfolioLine:
        vol = math.sqrt(float(w @ cov @ w) * periods)
        ex = float(expected @ w) * periods
        return PortfolioLine(
            key, [float(x) for x in w], ex, vol, ex / vol if vol > 0 else None,
            None if spread is None else [float(x) for x in spread.low],
            None if spread is None else [float(x) for x in spread.high],
            None if spread is None else [float(x) for x in spread.mean],
        )

    options = {"cap": cap, "returns": returns, "prior": sample.weights}
    chosen = _settled(lambda: {s: pf.choose(s, excess, method, **options) for s in pf.STRATEGIES + pf.MORE_STRATEGIES})
    resampled = (pf.MIN_VARIANCE, pf.MAX_SHARPE, pf.HRP, pf.ERC)
    spreads = _settled(lambda: pf.resample(excess, resampled, method, draws, **options)) if draws > 0 else {}
    portfolios = [line(NOW, sample.weights)]
    portfolios += [line(s, w, spreads.get(s)) for s, w in chosen.items() if w is not None and s in pf.STRATEGIES]
    erc = line(pf.ERC, chosen[pf.ERC], spreads.get(pf.ERC))
    curve = [
        (math.sqrt(float(w @ cov @ w) * periods), float(expected @ w) * periods)
        for w in _settled(lambda: pf.frontier(expected, cov, cap=cap))
    ]
    contributions = {p.key: [float(x) for x in pf.risk_contributions(np.array(p.weights), cov)] for p in (*portfolios, erc)}
    ruled = [p for p in (*portfolios, erc) if p.key in (pf.HRP, pf.ERC)]  # the cap does not apply to these
    over = [] if cap is None else [(p.key, max(p.weights)) for p in ruled if max(p.weights) > cap + 1e-9]
    cash_total = float(np.prod(1 + sample.cash) - 1)
    shrinkage = pf.ledoit_wolf(excess)[1] if method == pf.SHRUNK else None
    return FrontierReport(
        sample, method, shrinkage, assets, portfolios, curve, _annual_growth(cash_total, span), draws,
        [sample.codes[i] for i in pf.hrp_order(cov)], cap, returns, shrink, erc, contributions, over,
    )


# --------------------------------------------------------------------------- out of sample


@dataclass(frozen=True)
class WalkLine:
    key: str
    grew: float
    """Return a year over the test (compounded), after trading costs."""
    excess: float
    volatility: float
    sharpe: float | None
    drawdown: float
    turnover: float
    p_value: float | None
    """That its Sharpe ratio equals that of equal weights."""
    ahead: list[float]
    """Its growth of 1 over that of equal weights, minus 1, at each day of the test."""
    weights: list[float]
    fallbacks: int = 0
    robust_p: float | None = None
    """The same, by the test that allows for autocorrelation and heavy tails (Ledoit & Wolf)."""
    fees: float = 0.0
    """Trading costs paid a year, as a share of the portfolio's value."""


@dataclass(frozen=True)
class WalkReport:
    sample: Sample
    method: str
    window: int
    step: int
    days: list[date]
    """The days of the test, the first being its start."""
    lines: list[WalkLine]
    cash_grew: float
    cap: float | None = None
    returns: str = pf.SAMPLE_MEANS
    cost: float = 0.0
    """The share of every amount bought or sold that went in costs."""
    extra: list[WalkLine] = field(default_factory=list)
    """The portfolios of the "more" part (equal risk contribution)."""

    @property
    def tested(self) -> int:
        return len(self.days) - 1

    @property
    def unit(self) -> str:
        return self.sample.unit


def walk_report(
    session: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    paths: list[str] | None = None,
    frequency: str = WEEKLY,
    risk_free: float | None = None,
    method: str = pf.SHRUNK,
    window: int | None = None,
    step: int | None = None,
    market: MarketData | None = None,
    unit: str = TRY_UNIT,
    cap: float | None = None,
    returns: str = pf.SAMPLE_MEANS,
    also: Sequence[str] = (),
    cost: float = 0.0,
    robust_draws: int = 1000,
) -> WalkReport:
    """Each portfolio chosen from the past only, held, chosen again.

    The more parts: ``unit``, ``cap``, ``returns`` and ``also`` as in :func:`frontier_report`; ``cost`` (the share of
    every amount bought or sold that is paid in costs, as a fraction); and the robust test of every Sharpe ratio
    against equal weights (``robust_draws`` bootstrap draws)."""
    if method not in pf.COVARIANCES:
        raise FinanceError(f"The covariance is one of: {', '.join(pf.COVARIANCES)}.")
    check_options(unit, cap, returns, cost)
    sample = build_sample(
        session, start=start, end=end, paths=paths, frequency=frequency, risk_free=risk_free, market=market, unit=unit, also=also,
    )
    t, n = sample.returns.shape
    check_cap(cap, n)
    cap = None if cap is not None and cap >= 1 else cap
    window = window or min(WINDOWS[frequency], t // 2)
    step = step or STEPS[frequency]
    if window < max(n + 2, 10):
        raise FinanceError(f"The window must be at least {max(n + 2, 10)} periods for {n} assets.")
    if step < 1:
        raise FinanceError("The portfolios are chosen again every 1 or more periods.")
    if t - window < 10:
        raise FinanceError(
            f"{t} {frequency} returns with a window of {window} leave {max(t - window, 0)} to test on; at least 10 are "
            "needed. Get older prices with 'finance price update --start YYYY-MM-DD', or shorten the window."
        )
    periods = sample.periods
    cash = sample.cash[window:]
    options = {"cap": cap}
    choosers = {
        NOW: lambda s: sample.weights,
        pf.EQUAL: lambda s: pf.equal_weights(n),
        pf.MIN_VARIANCE: lambda s: pf.choose(pf.MIN_VARIANCE, s, method, **options),
        pf.MAX_SHARPE: lambda s: pf.choose(pf.MAX_SHARPE, s, method, returns=returns, prior=sample.weights, **options),
        pf.HRP: lambda s: pf.choose(pf.HRP, s, method),
        pf.ERC: lambda s: pf.choose(pf.ERC, s, method),
    }
    walks = _settled(lambda: {
        key: pf.walk_forward(
            sample.returns, sample.cash, window, step, chooser, lambda s: pf.choose(pf.MIN_VARIANCE, s, method, **options), cost,
        )
        for key, chooser in choosers.items()
    })
    days = sample.days[window:]
    span = (days[-1] - days[0]).days
    years = max(span, 1) / 365
    base = walks[pf.EQUAL].returns
    base_growth = np.cumprod(1 + base)

    def make(key: str) -> WalkLine:
        walk = walks[key]
        excess = walk.returns - cash
        growth = np.cumprod(1 + walk.returns)
        against = key != pf.EQUAL
        return WalkLine(
            key, _annual_growth(float(growth[-1] - 1), span), float(excess.mean() * periods),
            float(excess.std(ddof=1) * math.sqrt(periods)), pf.sharpe(excess, periods), pf.max_drawdown(walk.returns),
            walk.turnover, pf.sharpe_difference_p(excess, base - cash) if against else None,
            [0.0, *(float(x) for x in growth / base_growth - 1)], [float(x) for x in walk.weights], walk.fallbacks,
            pf.sharpe_difference_robust_p(excess, base - cash, draws=robust_draws) if against and robust_draws > 0 else None,
            walk.fees / years,
        )

    return WalkReport(
        sample, method, window, step, days, [make(key) for key in ORDER],
        _annual_growth(float(np.prod(1 + cash) - 1), span), cap, returns, cost, [make(key) for key in MORE_ORDER],
    )


# --------------------------------------------------------------------------- cash as a benchmark of the returns


@dataclass(frozen=True)
class CashBenchmark:
    total: float
    """What the lira earned at the policy rate from the day before the start to the end."""
    year: float | None
    source: str


def cash_benchmark(rates: RateSteps, source: str, start: date, end: date) -> CashBenchmark | None:
    first = start - timedelta(days=1)
    if not rates or rates.first > first or end <= first:
        return None
    total = rates.growth(first, end) - 1
    return CashBenchmark(total, _annual_growth(total, (end - first).days), source)

