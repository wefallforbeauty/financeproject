"""The more parts of portfolio theory (05b): a cap on every holding, equal risk contribution, the share of the risk
each holding brings, Bayes–Stein and Black–Litterman means, the robust test of two Sharpe ratios, trading costs.

The capped optimizer is checked by the conditions an optimum must meet and against figures worked with scipy's SLSQP
(scipy 1.18, which the program does not need); the means against the formulas written out with matrix inverses (Jorion
1986 as Riskfolio-Lib 7 has it; the matrix form of Black–Litterman); the robust test by its size on autocorrelated
returns, which Jobson–Korkie's test gets wrong.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from financeproject.core import portfolio as pf
from tests.test_portfolio import FIXED, random_returns

MEAN = np.array([0.05, 0.08, 0.02, 0.03, 0.01])


# --------------------------------------------------------------------------- a cap on every holding


def capped_gap(q: np.ndarray, c: np.ndarray, cap: float, w: np.ndarray) -> float:
    """How far ``w`` is from the optimum conditions of min ½w'Qw − c'w, Σw = 1, 0 ≤ w ≤ cap (0 = optimal)."""
    scale = np.trace(q) / len(w)
    g = (q @ w - c) / scale
    free = (w > 1e-9) & (w < cap - 1e-9)
    if not free.any():  # a vertex: some multiplier must fit between the bounds' conditions
        nu = float(np.max(g[w >= cap - 1e-9])) if (w >= cap - 1e-9).any() else 0.0
        stationarity = 0.0
    else:
        nu = float(g[free].mean())
        stationarity = float(np.abs(g[free] - nu).max())
    low = float(max(0.0, -(g[w <= 1e-9] - nu).min())) if (w <= 1e-9).any() else 0.0  # at zero: g ≥ ν
    high = float(max(0.0, (g[w >= cap - 1e-9] - nu).max())) if (w >= cap - 1e-9).any() else 0.0  # at the cap: g ≤ ν
    return max(stationarity, low, high, abs(w.sum() - 1), float(-w.min()), float(w.max() - cap))


@settings(max_examples=150, deadline=None)
@given(st.integers(0, 10**6), st.integers(2, 9), st.floats(0.0, 1.0), st.floats(0.0, 3.0))
def test_the_capped_optimizer_meets_the_optimum_conditions(seed, n, room, pull):
    rng = np.random.default_rng(seed)
    x = random_returns(seed, t=n + 3 + int(rng.integers(0, 60)), n=n)
    if rng.random() < 0.2:
        x[:, -1] = x[:, 0]  # two identical assets
    cov, mean = pf.sample_covariance(x), x.mean(axis=0)
    cap = 1 / n + room * (1 - 1 / n)  # from "only equal weights" to no cap at all
    c = pull * mean
    w = pf.solve_capped(cov, c, cap)
    assert capped_gap(cov, c, cap, w) < 1e-7
    best = pf.max_sharpe(mean, cov, min(cap, 0.999))
    if best is None:
        assert mean @ pf.top_mean(mean, min(cap, 0.999)) <= 0
    else:
        ratio = mean @ best / np.sqrt(best @ cov @ best)
        assert best.max() <= min(cap, 0.999) + 1e-12 and abs(best.sum() - 1) < 1e-12
        for other in (pf.equal_weights(n), pf.min_variance(cov, min(cap, 0.999)), pf.top_mean(mean, min(cap, 0.999))):
            assert ratio >= mean @ other / np.sqrt(other @ cov @ other) - 1e-9


def test_a_cap_that_does_not_bind_changes_nothing():
    x = random_returns(21, n=6)
    cov, mean = pf.sample_covariance(x), x.mean(axis=0)
    least, best = pf.min_variance(cov), pf.max_sharpe(mean, cov)
    assert pf.min_variance(cov, 0.9) == pytest.approx(least, abs=1e-10) or least.max() > 0.9
    roomy = max(least.max(), best.max()) + 0.01
    assert pf.min_variance(cov, roomy) == pytest.approx(least, abs=1e-9)
    assert pf.max_sharpe(mean, cov, roomy) == pytest.approx(best, abs=1e-8)
    assert pf.min_variance(cov, 1.0) == pytest.approx(least) and pf.max_sharpe(mean, cov, 1.0) == pytest.approx(best)
    assert pf.min_variance(cov, None) == pytest.approx(least)


def test_figures_worked_with_scipy():
    # min ½... and max Sharpe on the covariance FIXED with SLSQP started 20 times from random points
    assert pf.min_variance(FIXED, 0.5) == pytest.approx([0.08651281, 0.01394077, 0.33295536, 0.06659107, 0.5], abs=1e-6)
    assert pf.max_sharpe(MEAN, FIXED, 0.5) == pytest.approx([0.151496, 0.10592116, 0.14052388, 0.14585526, 0.4562037], abs=1e-6)
    assert pf.min_variance(FIXED, 0.3) == pytest.approx([0.14267723, 0.03213487, 0.3, 0.2251879, 0.3], abs=1e-6)
    best = pf.max_sharpe(MEAN, FIXED, 0.3)
    assert best == pytest.approx([0.18038061, 0.12788097, 0.19439692, 0.19734149, 0.3], abs=1e-6)
    assert MEAN @ best / np.sqrt(best @ FIXED @ best) == pytest.approx(0.40268949, abs=1e-7)
    # the same without a cap, which the exact tangency program gives
    assert pf.max_sharpe(MEAN, FIXED) == pytest.approx([0.151496, 0.10592116, 0.14052388, 0.14585526, 0.4562037], abs=1e-6)
    assert pf.min_variance(FIXED) == pytest.approx([0.04777038, 0.00139041, 0.12647021, 0.0, 0.824369], abs=1e-6)


def test_the_tightest_cap_leaves_equal_weights_and_a_tighter_one_is_refused():
    x = random_returns(5, n=4)
    cov, mean = pf.sample_covariance(x), x.mean(axis=0)
    assert pf.min_variance(cov, 0.25) == pytest.approx(np.full(4, 0.25))
    assert pf.max_sharpe(np.abs(mean) + 0.01, cov, 0.25) == pytest.approx(np.full(4, 0.25))
    with pytest.raises(ValueError):
        pf.min_variance(cov, 0.2)
    with pytest.raises(ValueError):
        pf.solve_capped(cov, None, 0.1)


def test_a_cap_lowers_the_best_ratio_step_by_step_and_may_leave_none():
    x = random_returns(8, n=7)
    cov, mean = pf.sample_covariance(x), x.mean(axis=0)
    ratios = []
    for cap in (1.0, 0.6, 0.4, 0.3, 0.2, 1 / 7 + 1e-3):
        w = pf.max_sharpe(mean, cov, cap)
        assert w is not None and w.max() <= cap + 1e-12
        ratios.append(float(mean @ w / np.sqrt(w @ cov @ w)))
    assert all(b <= a + 1e-12 for a, b in zip(ratios, ratios[1:]))
    # one asset earned more than cash; with a cap of 40 % the rest must be held too, and they lost
    losing = np.array([0.01, -0.05, -0.05, -0.05, -0.05])
    assert pf.max_sharpe(losing, np.eye(5) * 0.01) is not None
    assert pf.max_sharpe(losing, np.eye(5) * 0.01, 0.4) is None
    assert pf.max_sharpe(np.full(3, 0.01), np.eye(3) * 0.01, 0.5) == pytest.approx(np.full(3, 1 / 3))


def test_the_frontier_under_a_cap():
    x = random_returns(11)
    cov, mean = pf.sample_covariance(x), x.mean(axis=0)
    cap = 0.45
    points = pf.frontier(mean, cov, 40, cap)
    means = [float(mean @ w) for w in points]
    assert points[0] == pytest.approx(pf.min_variance(cov, cap))
    assert points[-1] == pytest.approx(pf.top_mean(mean, cap), abs=1e-7)
    assert all(b >= a - 1e-12 for a, b in zip(means, means[1:])) and len(points) > 8
    assert all(w.max() <= cap + 1e-12 and abs(w.sum() - 1) < 1e-9 and w.min() >= 0 for w in points)
    # a cap can only cost: for every λ the capped optimum is no better than the uncapped one
    scale = np.trace(cov) / 5
    for lam in (0.0, 0.1, 1.0, 10.0):
        c = lam * scale / (mean.max() - mean.min()) * mean
        free_w, capped_w = pf.solve_qp(cov, np.ones(5), c), pf.solve_capped(cov, c, cap)
        assert 0.5 * capped_w @ cov @ capped_w - c @ capped_w >= 0.5 * free_w @ cov @ free_w - c @ free_w - 1e-12
    assert float(mean @ points[-1]) <= mean.max() and float(points[0] @ cov @ points[0]) >= float(pf.min_variance(cov) @ cov @ pf.min_variance(cov)) - 1e-15
    assert pf.top_mean(np.array([3.0, 1.0, 2.0]), 0.5) == pytest.approx([0.5, 0.0, 0.5])
    assert pf.top_mean(np.array([3.0, 1.0, 2.0])) == pytest.approx([1.0, 0.0, 0.0])


# --------------------------------------------------------------------------- the share of the risk


def test_risk_contributions_add_up_and_follow_the_definition():
    w = np.array([0.4, 0.3, 0.1, 0.1, 0.1])
    shares = pf.risk_contributions(w, FIXED)
    assert shares.sum() == pytest.approx(1.0)
    assert shares == pytest.approx([0.43563363, 0.52396487, 0.01706399, 0.01907152, 0.004266], abs=1e-7)
    # the definition, by hand: how much the variance moves when one weight moves, times the weight
    eps = 1e-6
    variance = w @ FIXED @ w
    for i in range(5):
        bumped = w.copy()
        bumped[i] += eps
        assert w[i] * ((bumped @ FIXED @ bumped) - variance) / eps / 2 / variance == pytest.approx(shares[i], abs=1e-5)
    assert pf.risk_contributions(np.ones(1), np.array([[0.04]])).tolist() == [1.0]
    hedge = np.array([[0.04, -0.03], [-0.03, 0.04]])  # an asset that offsets the other brings a negative share
    assert pf.risk_contributions(np.array([0.8, 0.2]), hedge)[1] < 0
    assert pf.risk_contributions(np.ones(2), np.zeros((2, 2))).tolist() == [0.0, 0.0]


def test_equal_risk_contribution():
    w = pf.equal_risk_contribution(FIXED)
    assert w == pytest.approx([0.11782119, 0.07582135, 0.20371899, 0.14648733, 0.45615113], abs=1e-6)
    assert pf.risk_contributions(w, FIXED) == pytest.approx(np.full(5, 0.2), abs=1e-9)
    # uncorrelated assets: in inverse proportion to their volatilities; two assets: so, whatever the correlation
    diagonal = np.diag([0.04, 0.01, 0.09])
    inverse = 1 / np.sqrt(np.diag(diagonal))
    assert pf.equal_risk_contribution(diagonal) == pytest.approx(inverse / inverse.sum())
    for correlation in (-0.5, 0.0, 0.9):
        two = np.array([[0.04, correlation * 0.2 * 0.1], [correlation * 0.2 * 0.1, 0.01]])
        assert pf.equal_risk_contribution(two) == pytest.approx([1 / 3, 2 / 3])
    # a change of units changes nothing; one asset is all there is
    assert pf.equal_risk_contribution(FIXED * 1e4) == pytest.approx(w, abs=1e-9)
    assert pf.equal_risk_contribution(np.array([[0.04]])).tolist() == [1.0]


@settings(max_examples=80, deadline=None)
@given(st.integers(0, 10**6), st.integers(2, 10))
def test_equal_risk_contribution_is_equal_for_any_covariance(seed, n):
    cov = pf.covariance(random_returns(seed, t=n + 5 + seed % 80, n=n))
    w = pf.equal_risk_contribution(cov)
    assert w.min() > 0 and w.sum() == pytest.approx(1.0)
    assert pf.risk_contributions(w, cov) == pytest.approx(np.full(n, 1 / n), abs=1e-8)


# --------------------------------------------------------------------------- the means


def jorion(x: np.ndarray) -> tuple[np.ndarray, float]:
    """Bayes–Stein as Jorion (1986) writes it and Riskfolio-Lib codes it, with matrix inverses."""
    t, n = x.shape
    mu = x.mean(axis=0).reshape(-1, 1)
    inverse = np.linalg.inv(np.cov(x, rowvar=False))
    ones = np.ones((n, 1))
    target = ((ones.T @ inverse @ mu) / (ones.T @ inverse @ ones)).item()
    gap = mu - target
    shrink = (n + 2) / ((n + 2) + t * (gap.T @ inverse @ gap).item())
    return ((1 - shrink) * mu + shrink * target).ravel(), shrink


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 10**6), st.integers(2, 8))
def test_bayes_stein_is_jorions_formula(seed, n):
    x = random_returns(seed, t=n + 20 + seed % 100, n=n)
    expected, shrink = jorion(x)
    got, w = pf.bayes_stein(x.mean(axis=0), pf.sample_covariance(x), len(x))
    assert got == pytest.approx(expected, rel=1e-9, abs=1e-15) and w == pytest.approx(shrink, abs=1e-12)
    assert 0 < w < 1
    # the means move towards one value and keep their order
    target = float(np.ones(n) @ np.linalg.solve(pf.sample_covariance(x), x.mean(axis=0))) / float(np.ones(n) @ np.linalg.solve(pf.sample_covariance(x), np.ones(n)))
    assert np.abs(got - target).max() <= np.abs(x.mean(axis=0) - target).max() + 1e-15


def test_bayes_stein_shrinks_less_when_the_means_differ_more_and_helps_in_simulation():
    x = random_returns(2, t=150, n=5)
    cov = pf.sample_covariance(x)
    mean = x.mean(axis=0)
    shrunk = [pf.bayes_stein(mean * k + (1 - k) * mean.mean(), cov, 150)[1] for k in (0.2, 1, 5)]
    assert shrunk[0] > shrunk[1] > shrunk[2]
    # equal means: they are the target already, so the shrinkage is complete and nothing moves
    same, w = pf.bayes_stein(np.full(5, 0.01), cov, 150)
    assert same == pytest.approx(np.full(5, 0.01)) and w == pytest.approx(1.0)
    # ... the mean squared error of the means is lower than the sample's (James–Stein), on average
    rng = np.random.default_rng(7)
    n, t = 8, 120
    truth = rng.normal(0.002, 0.002, n)
    a = rng.normal(size=(n, n)) * 0.01
    chol = np.linalg.cholesky(a @ a.T + np.diag(rng.uniform(1e-5, 1e-4, n)))
    own = shrunk_error = 0.0
    for _ in range(300):
        sample = truth + rng.normal(size=(t, n)) @ chol.T
        m = sample.mean(axis=0)
        own += float(((m - truth) ** 2).sum())
        shrunk_error += float(((pf.bayes_stein(m, pf.sample_covariance(sample), t)[0] - truth) ** 2).sum())
    assert shrunk_error < 0.6 * own


def test_black_litterman_is_the_matrix_formula_and_the_average_of_two_means():
    x = random_returns(4, t=130, n=6)
    cov, mean = pf.covariance(x), x.mean(axis=0)
    prior = np.array([0.5, 0.2, 0.1, 0.1, 0.1, 0.0])
    t = len(x)
    implied = pf.RISK_AVERSION * cov @ prior
    both = pf.black_litterman(mean, cov, prior, t)
    assert both == pytest.approx((implied + mean) / 2)  # τ = 1/T: the prior and the data count the same
    for tau in (1 / t, 0.05, 1.0):
        precision = np.linalg.inv(tau * cov)
        omega_inverse = np.linalg.inv(cov / t)
        posterior = np.linalg.inv(precision + omega_inverse) @ (precision @ implied + omega_inverse @ mean)  # P = I, Q = x̄
        assert pf.black_litterman(mean, cov, prior, t, tau=tau) == pytest.approx(posterior, rel=1e-9)
    # nothing held: the prior is zero, and the means are halved towards cash
    assert pf.black_litterman(mean, cov, np.zeros(6), t) == pytest.approx(mean / 2)
    # a prior that counts for nothing leaves the sample's means
    assert pf.black_litterman(mean, cov, prior, t, tau=1e9) == pytest.approx(mean, abs=1e-8)


def test_the_means_the_best_ratio_is_chosen_from():
    x = random_returns(6, t=140, n=5)
    cov = pf.covariance(x)
    held = np.full(5, 0.2)
    assert pf.expected_returns(x, cov) == pytest.approx(x.mean(axis=0))
    assert pf.expected_returns(x, cov, pf.BAYES_STEIN) == pytest.approx(pf.bayes_stein(x.mean(axis=0), pf.sample_covariance(x), 140)[0])
    assert pf.expected_returns(x, cov, pf.BLACK_LITTERMAN, held) == pytest.approx(pf.black_litterman(x.mean(axis=0), cov, held, 140))
    with pytest.raises(ValueError):
        pf.expected_returns(x, cov, pf.BLACK_LITTERMAN)
    with pytest.raises(ValueError):
        pf.expected_returns(x, cov, "tea leaves")
    sample = pf.choose(pf.MAX_SHARPE, x)
    shrunk = pf.choose(pf.MAX_SHARPE, x, returns=pf.BAYES_STEIN)
    assert not np.allclose(sample, shrunk) and abs(shrunk.sum() - 1) < 1e-12
    capped = pf.choose(pf.MAX_SHARPE, x, cap=0.3, returns=pf.BLACK_LITTERMAN, prior=held)
    assert capped.max() <= 0.3 + 1e-12
    assert pf.choose(pf.MIN_VARIANCE, x, cap=0.3).max() <= 0.3 + 1e-12
    assert pf.choose(pf.ERC, x) == pytest.approx(pf.equal_risk_contribution(cov))
    # the cap leaves hierarchical risk parity and equal risk contribution as their rules make them
    assert pf.choose(pf.HRP, x, cap=0.3) == pytest.approx(pf.hrp(cov))
    spread = pf.resample(x, (pf.MIN_VARIANCE, pf.MAX_SHARPE, pf.ERC), draws=20, cap=0.4, returns=pf.BAYES_STEIN)
    assert set(spread) == {pf.MIN_VARIANCE, pf.MAX_SHARPE, pf.ERC} and spread[pf.MAX_SHARPE].high.max() <= 0.4 + 1e-12


# --------------------------------------------------------------------------- the robust test of two Sharpe ratios


def slow_robust_p(a, b, block, draws, seed):
    """The test written one draw at a time (the draws are the same numbers as the program's)."""
    t = len(a)

    def parts(x, y):
        mu1, mu2, g1, g2 = x.mean(), y.mean(), (x * x).mean(), (y * y).mean()
        v1, v2 = g1 - mu1**2, g2 - mu2**2
        grad = np.array([g1 / v1**1.5, -g2 / v2**1.5, -mu1 / (2 * v1**1.5), mu2 / (2 * v2**1.5)])
        return mu1 / math.sqrt(v1) - mu2 / math.sqrt(v2), grad, (mu1, mu2, g1, g2)

    delta, grad, (mu1, mu2, g1, g2) = parts(a, b)
    y = np.column_stack([a - mu1, b - mu2, a * a - g1, b * b - g2])
    # the kernel estimate: Parzen weights, Andrews' bandwidth from an AR(1) for each column
    rho, sigma2 = [], []
    for k in range(4):
        r = float(y[1:, k] @ y[:-1, k] / (y[:-1, k] @ y[:-1, k]))
        r = max(-0.97, min(0.97, r))
        rho.append(r)
        sigma2.append(float(((y[1:, k] - r * y[:-1, k]) ** 2).sum() / (t - 1)))
    alpha = sum(4 * r**2 * s**2 / (1 - r) ** 8 for r, s in zip(rho, sigma2)) / sum(s**2 / (1 - r) ** 4 for r, s in zip(rho, sigma2))
    bandwidth = 2.6614 * (alpha * t) ** 0.2
    psi = y.T @ y / t
    for j in range(1, min(t - 1, int(bandwidth)) + 1):
        x_ = j / bandwidth
        k_ = 1 - 6 * x_**2 + 6 * x_**3 if x_ <= 0.5 else 2 * (1 - x_) ** 3
        gamma = y[j:].T @ y[:-j] / t
        psi = psi + k_ * (gamma + gamma.T)
    observed = abs(delta) / math.sqrt(grad @ psi @ grad / t)
    blocks = -(-t // block)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, t, size=(draws, blocks))
    count = 0
    for m in range(draws):
        index = np.concatenate([(starts[m, j] + np.arange(block)) % t for j in range(blocks)])
        xa, xb = a[index], b[index]
        d_star, g_star, (m1, m2, q1, q2) = parts(xa, xb)
        ys = np.column_stack([xa - m1, xb - m2, xa * xa - q1, xb * xb - q2])
        sums = [ys[j * block : (j + 1) * block].sum(axis=0) / math.sqrt(block) for j in range(blocks)]
        omega = sum(np.outer(z, z) for z in sums) / blocks
        count += abs(d_star - delta) / math.sqrt(g_star @ omega @ g_star / (blocks * block)) >= observed
    return (1 + count) / (1 + draws)


def pair(seed, t=90, gap=0.0, autocorrelation=0.0):
    rng = np.random.default_rng(seed)
    z = rng.multivariate_normal([0, 0], [[1, 0.5], [0.5, 1]], size=t)
    e = np.empty_like(z)
    e[0] = z[0]
    for i in range(1, t):
        e[i] = autocorrelation * e[i - 1] + math.sqrt(1 - autocorrelation**2) * z[i]
    return 0.1 + gap + e[:, 0], 0.1 + e[:, 1]


def test_the_robust_test_is_what_the_paper_describes():
    for seed, gap, rho in ((1, 0.0, 0.0), (2, 0.25, 0.0), (3, 0.0, 0.4), (4, 0.15, -0.3)):
        a, b = pair(seed, gap=gap, autocorrelation=rho)
        block = max(1, round(len(a) ** (1 / 3)))
        assert pf.sharpe_difference_robust_p(a, b, draws=300, seed=9) == pytest.approx(slow_robust_p(a, b, block, 300, 9), abs=1e-12)
        assert pf.sharpe_difference_robust_p(a, b, block=3, draws=200, seed=5) == pytest.approx(slow_robust_p(a, b, 3, 200, 5), abs=1e-12)


def test_the_robust_test_in_simple_cases():
    a, b = pair(1)
    assert pf.sharpe_difference_robust_p(a, a) is None  # the same series: the difference and its error are both zero
    # the same p whichever is called first, and the same on every run
    assert pf.sharpe_difference_robust_p(a, b) == pytest.approx(pf.sharpe_difference_robust_p(b, a), abs=1e-12)
    assert pf.sharpe_difference_robust_p(a, b) == pf.sharpe_difference_robust_p(a, b)
    big_a, big_b = pair(3, t=120, gap=0.8)
    assert pf.sharpe_difference_robust_p(big_a, big_b) < 0.01  # one earned far more per unit of risk
    # it agrees with Jobson–Korkie–Memmel where that test is right (independent draws, no tails)
    for seed in range(5):
        x, y = pair(10 + seed, t=200, gap=0.1)
        assert abs(pf.sharpe_difference_robust_p(x, y, draws=2000) - pf.sharpe_difference_p(x, y)) < 0.1
    # too short, no variation, different lengths: no answer
    assert pf.sharpe_difference_robust_p(a[:9], b[:9]) is None
    assert pf.sharpe_difference_robust_p(a, np.full(len(a), 0.01)) is None
    assert pf.sharpe_difference_robust_p(a, b[:-1]) is None


def test_the_robust_test_keeps_its_size_where_jobson_korkie_does_not():
    # equal Sharpe ratios and returns that follow each other (an autoregression of 0.35): Jobson–Korkie rejects
    # far more than the 10 % it promises, the robust test about 10 %
    jkm = robust = 0
    runs = 120
    for seed in range(runs):
        a, b = pair(1000 + seed, t=120, autocorrelation=0.35)
        jkm += pf.sharpe_difference_p(a, b) < 0.10
        robust += pf.sharpe_difference_robust_p(a, b, draws=299, seed=seed) < 0.10
    assert jkm / runs > 0.18
    assert 0.03 < robust / runs < 0.17


# --------------------------------------------------------------------------- trading costs


def test_a_rebalancing_costs_a_share_of_what_is_bought_and_sold():
    returns = np.column_stack([np.full(8, 0.01), np.full(8, 0.02)])
    risk_free = np.zeros(8)
    picks = iter([np.array([1.0, 0.0]), np.array([0.0, 1.0]), np.array([0.5, 0.5])])
    walk = pf.walk_forward(returns, risk_free, 2, 2, lambda s: next(picks), cost=0.01)
    # from 2 on: asset 0 for 2 periods; then a switch to asset 1 (all sold, all bought: 2 × 100 % × 1 % = 2 %); then half and half
    assert walk.returns[:2] == pytest.approx([0.01, 0.01])
    assert walk.returns[2] == pytest.approx(1.02 * 0.98 - 1) and walk.returns[3] == pytest.approx(0.02)
    # the second switch sells half the portfolio and buys half: 2 × 50 % × 1 % = 1 %
    assert walk.returns[4] == pytest.approx(1.015 * 0.99 - 1)
    assert walk.returns[5] == pytest.approx(0.02 - 0.5 * 1.01 / 1.015 * 0.01)  # the weights have drifted a little
    assert walk.fees == pytest.approx(0.02 + 0.01) and walk.turnover == pytest.approx((1.0 + 0.5) / 2)
    free = iter([np.array([1.0, 0.0]), np.array([0.0, 1.0]), np.array([0.5, 0.5])])
    none = pf.walk_forward(returns, risk_free, 2, 2, lambda s: next(free))
    assert none.fees == 0.0 and none.returns[2] == pytest.approx(0.02)
    # holding the same weights all along, the drift is traded back
    drift = pf.walk_forward(returns, risk_free, 2, 2, lambda s: np.array([0.5, 0.5]), cost=0.01)
    assert 0 < drift.fees < 0.003
    with pytest.raises(ValueError):
        pf.walk_forward(returns, risk_free, 2, 2, lambda s: np.array([0.5, 0.5]), cost=-0.1)
