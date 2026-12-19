"""Portfolio theory on a matrix of returns: what the efficient portfolios are, and how far to trust them.

Returns are a ``T × N`` array: ``T`` periods (weeks, by default) of ``N``
assets, in excess of the risk-free return of each period. All portfolios are
fully invested and long-only (weights ≥ 0, summing to 1): a household does not
sell short.

- **Inputs.** The mean vector and the covariance matrix of the sample, or the
  covariance shrunk towards equal correlations (Ledoit & Wolf 2004):
  ``Σ* = (1 − δ) S + δ F``, where ``F`` has the sample's variances and its
  average correlation for every pair, and the intensity ``δ`` minimizes the
  expected squared error, estimated from the data.
- **Least risk** (the global minimum variance portfolio): ``min w'Σw``.
- **Best ratio** (the tangency portfolio, Sharpe 1966): ``max μ'w / √(w'Σw)``.
  The ratio does not change when ``w`` is scaled, so it is found as
  ``min y'Σy`` with ``μ'y = 1, y ≥ 0`` and ``w = y / Σy``.
- **Efficient frontier** (Markowitz 1952): ``min ½ w'Σw − λ μ'w`` for λ from 0
  (least risk) up to where everything is in the asset with the highest mean.
- **Equal weights**, 1/N (DeMiguel, Garlappi & Uppal 2009).
- **Hierarchical risk parity** (López de Prado 2016): the assets are ordered
  by a single-linkage tree on their correlation distances, and the money is
  split down the ordered list in halves, each time in inverse proportion to
  the halves' variances. It needs no means and no matrix inversion.

The quadratic programs are solved by a primal active-set method (Nocedal &
Wright 2006, algorithm 16.3): exact for these small convex problems, with no
dependency beyond numpy.

- **Resampling** (Michaud 1989; Michaud & Michaud 2008): the periods are drawn
  again with replacement, the inputs estimated and the portfolios computed
  again, many times. The spread of the weights shows how much of a portfolio
  is the sample's noise.
- **Out of sample** (DeMiguel et al. 2009): each portfolio is chosen from the
  ``window`` periods before a day, held for ``step`` periods, and chosen
  again. The returns it earned afterwards are what its Sharpe ratio is
  computed from, and tested against equal weights (Jobson & Korkie 1981 with
  Memmel's 2003 correction).

Further, for the "more" parts of the reports (05b):

- **A cap on every holding**: ``0 ≤ w ≤ cap``. The same active-set method,
  with variables fixed at either bound; the best ratio under a cap is found
  along the frontier, where it is the point at which ``λ·m = σ²`` (``m`` the
  mean and ``σ²`` the variance of the portfolio chosen with ``λ``).
- **Equal risk contribution** (Maillard, Roncalli & Teïletche 2010): every
  holding adds the same share to the portfolio's risk, ``w_i (Σw)_i`` equal for
  all ``i``. Solved as the convex problem ``min ½ y'Σy − Σ ln y_i`` by Newton's
  method (Spinu 2013); ``w = y / Σy``. :func:`risk_contributions` gives the
  shares of any portfolio.
- **Expected returns less noisy than the sample's**: Bayes–Stein (Jorion 1986),
  the means shrunk towards the mean of the least risk portfolio by a factor
  the data decide; and Black–Litterman (1992) with the sample's means as the
  views, the prior being the returns that would make today's holdings the
  best choice (``Π = δΣw``).
- **A robust test of two Sharpe ratios** (Ledoit & Wolf 2008): the difference of
  the ratios divided by a standard error that allows for autocorrelation and
  heavy tails (a kernel estimate, Parzen with Andrews' 1991 bandwidth), and the
  distribution of that ratio under equal Sharpe ratios found by a circular
  block bootstrap.
- **Trading costs** in the out-of-sample test: a share of every amount bought or
  sold at a rebalancing.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

SAMPLE, SHRUNK = "sample", "shrunk"
COVARIANCES = (SHRUNK, SAMPLE)
SAMPLE_MEANS, BAYES_STEIN, BLACK_LITTERMAN = "sample", "bayes_stein", "black_litterman"
RETURN_ESTIMATORS = (SAMPLE_MEANS, BAYES_STEIN, BLACK_LITTERMAN)
EQUAL, MIN_VARIANCE, MAX_SHARPE, HRP, ERC = "equal", "min_variance", "max_sharpe", "hrp", "erc"
STRATEGIES = (EQUAL, MIN_VARIANCE, MAX_SHARPE, HRP)
"""The portfolios the reports show first."""
MORE_STRATEGIES = (ERC,)
"""The portfolios of the "more" parts."""
RISK_AVERSION = 2.5
"""δ of Black–Litterman's prior: a portfolio with a variance of 1 % a year is expected to earn 2.5 % above cash
(He & Litterman 1999 use about 2.5; Black & Litterman 1992 about 3)."""


class NotConverged(ArithmeticError):
    """The optimizer did not reach an optimum (not seen in practice; a guard)."""


# --------------------------------------------------------------------------- inputs


def sample_covariance(returns: np.ndarray) -> np.ndarray:
    """The unbiased sample covariance of the columns."""
    x = returns - returns.mean(axis=0)
    return x.T @ x / (len(returns) - 1)


def _variances(cov: np.ndarray) -> np.ndarray:
    """The diagonal, kept above zero: an asset that did not move at all in a sample is the least risky
    one, not a division by zero."""
    diagonal = np.diag(cov)
    return np.maximum(diagonal, max(1e-12 * float(diagonal.mean()), 1e-300))


def ledoit_wolf(returns: np.ndarray) -> tuple[np.ndarray, float]:
    """The covariance shrunk towards equal correlations, and the shrinkage intensity δ in [0, 1].

    The target ``F`` keeps every variance of the sample ``S`` and gives every pair the average
    correlation ``r̄``: ``f_ii = s_ii``, ``f_ij = r̄ √(s_ii s_jj)``. The estimate is
    ``δF + (1 − δ)S`` with ``δ = max(0, min(1, κ/T))`` and ``κ = (π − ρ)/γ`` (Ledoit & Wolf 2004,
    "Honey, I shrunk the sample covariance matrix", appendix B), where, with ``S`` and every
    average over the periods taken with divisor ``T``:

    - ``π = Σ_ij π_ij``, ``π_ij = avg_t (x_ti x_tj − s_ij)²``: the sampling error of ``S``;
    - ``ρ = Σ_i π_ii + r̄ Σ_{i≠j} √(s_jj/s_ii) ϑ_ij``, ``ϑ_ij = avg_t (x_ti² − s_ii)(x_ti x_tj − s_ij)``:
      how the errors of the target and of the sample move together;
    - ``γ = Σ_ij (f_ij − s_ij)²``: how far the target is from the sample.

    A target of equal variances (the same authors' other estimator) would not do here: a household's
    holdings differ a hundredfold in variance, and it would make the calmest one look risky.
    """
    t, n = returns.shape
    x = returns - returns.mean(axis=0)
    s = x.T @ x / t
    if n < 2:
        return s, 0.0
    sd = np.sqrt(_variances(s))
    scale = np.outer(sd, sd)
    r_bar = (float((s / scale).sum()) - n) / (n * (n - 1))
    target = r_bar * scale
    np.fill_diagonal(target, np.diag(s))
    gamma = float(((target - s) ** 2).sum())
    if gamma <= 1e-30 * float(np.trace(s)) ** 2:
        return s, 0.0  # two assets, or all correlations equal already: nothing to shrink
    x2 = x**2
    pi = x2.T @ x2 / t - s**2
    theta = (x**3).T @ x / t - np.diag(s)[:, None] * s
    np.fill_diagonal(theta, 0.0)
    rho = float(np.trace(pi)) + r_bar * float(((sd[None, :] / sd[:, None]) * theta).sum())
    delta = max(0.0, min(1.0, (float(pi.sum()) - rho) / gamma / t))
    return delta * target + (1 - delta) * s, float(delta)


def covariance(returns: np.ndarray, method: str = SHRUNK) -> np.ndarray:
    if method == SAMPLE:
        return sample_covariance(returns)
    if method == SHRUNK:
        return ledoit_wolf(returns)[0]
    raise ValueError(f"Unknown covariance estimator: {method}")


# --------------------------------------------------------------------------- the quadratic program


def solve_qp(q: np.ndarray, a: np.ndarray, c: np.ndarray | None = None, start: np.ndarray | None = None) -> np.ndarray:
    """``min ½ x'Qx − c'x`` subject to ``a'x = 1`` and ``x ≥ 0``, for a positive semi-definite ``Q``.

    Primal active-set method: the variables at zero form the working set; on
    the others the equality-constrained problem is solved exactly; a step
    that would make a variable negative stops there and fixes it at zero; at
    a solution of the working set, a variable whose multiplier is negative is
    set free. ``start`` is a feasible point to begin from.
    """
    n = len(a)
    scale = float(np.trace(q)) / n
    if scale <= 0:
        raise ValueError("The covariance matrix has no variance.")
    q = q / scale + 1e-12 * np.eye(n)  # the same minimizer; the ridge keeps equal assets apart
    c = np.zeros(n) if c is None else np.asarray(c, dtype=float) / scale
    a = np.asarray(a, dtype=float)
    if start is None:
        j = int(np.argmax(a))
        if a[j] <= 0:
            raise ValueError("No feasible point: a'x = 1 needs a positive coefficient.")
        x = np.zeros(n)
        x[j] = 1 / a[j]
    else:
        x = np.clip(np.asarray(start, dtype=float), 0, None)
        x = x / float(a @ x)
    fixed = x <= 0
    for _ in range(50 * n + 100):
        free = np.flatnonzero(~fixed)
        k = len(free)
        kkt = np.zeros((k + 1, k + 1))
        kkt[:k, :k] = q[np.ix_(free, free)]
        kkt[:k, k] = -a[free]
        kkt[k, :k] = a[free]
        rhs = np.append(c[free], 1.0)
        try:
            solution = np.linalg.solve(kkt, rhs)
        except np.linalg.LinAlgError:
            solution = np.linalg.lstsq(kkt, rhs, rcond=None)[0]
        target, nu = solution[:k], solution[k]
        step = target - x[free]
        size = max(1.0, float(np.abs(x).max()))
        if np.abs(step).max() <= 1e-11 * size:
            x[free] = np.clip(target, 0, None)
            multipliers = (q @ x - c - nu * a)[fixed]
            if multipliers.size == 0 or multipliers.min() >= -1e-9 * size:
                x[fixed] = 0.0
                return x
            fixed[np.flatnonzero(fixed)[int(np.argmin(multipliers))]] = False
            continue
        falling = step < -1e-300
        alpha, block = 1.0, None
        if falling.any():
            ratios = x[free][falling] / -step[falling]
            i = int(np.argmin(ratios))
            if ratios[i] < 1.0:
                alpha, block = float(max(ratios[i], 0.0)), free[np.flatnonzero(falling)[i]]
        x[free] = np.clip(x[free] + alpha * step, 0, None)
        if block is not None:
            x[block] = 0.0
            fixed[block] = True
    raise NotConverged("The optimizer did not converge.")


def solve_capped(q: np.ndarray, c: np.ndarray | None, cap: float, start: np.ndarray | None = None) -> np.ndarray:
    """``min ½ w'Qw − c'w`` subject to ``Σw = 1`` and ``0 ≤ w ≤ cap``, for a positive semi-definite ``Q``.

    The active-set method of :func:`solve_qp` with variables at either bound: each one is at zero, at the
    cap, or free; on the free ones the problem with the equality is solved exactly, a step stops at the
    first bound it reaches, and at a solution a bound is released when the multiplier says that moving off
    it lowers the objective. At least one variable always stays free (the equality needs it), so the
    constraints never become dependent, whatever the cap.
    """
    n = len(q)
    if cap * n < 1 - 1e-12:
        raise ValueError("The cap leaves no way to invest everything: it must be at least 1/N.")
    if cap * n <= 1 + 1e-12:
        return np.full(n, 1 / n)  # the only portfolio the cap allows
    scale = float(np.trace(q)) / n
    if scale <= 0:
        raise ValueError("The covariance matrix has no variance.")
    q = q / scale + 1e-12 * np.eye(n)
    c = np.zeros(n) if c is None else np.asarray(c, dtype=float) / scale
    if start is None:
        x = np.full(n, 1 / n)
    else:
        x = np.clip(np.asarray(start, dtype=float), 0, cap)
        x = x / x.sum()
    status = np.where(x <= 1e-12, -1, np.where(x >= cap - 1e-12, 1, 0))  # -1 at zero, +1 at the cap, 0 free
    for _ in range(100 * n + 200):
        free = np.flatnonzero(status == 0)
        if free.size == 0:  # a vertex: one variable is kept free, the one that decides the multiplier
            upper = np.flatnonzero(status == 1)
            gradient = q @ x - c
            j = int(upper[int(np.argmax(gradient[upper]))]) if upper.size else int(np.argmin(gradient))
            status[j] = 0
            free = np.array([j])
        fixed = np.flatnonzero(status != 0)
        k = len(free)
        kkt = np.zeros((k + 1, k + 1))
        kkt[:k, :k] = q[np.ix_(free, free)]
        kkt[:k, k] = -1.0
        kkt[k, :k] = 1.0
        rhs = np.empty(k + 1)
        rhs[:k] = c[free] - q[np.ix_(free, fixed)] @ x[fixed]
        rhs[k] = 1.0 - float(x[fixed].sum())
        try:
            solution = np.linalg.solve(kkt, rhs)
        except np.linalg.LinAlgError:
            solution = np.linalg.lstsq(kkt, rhs, rcond=None)[0]
        target, nu = solution[:k], solution[k]
        step = target - x[free]
        if np.abs(step).max() <= 1e-11:
            x[free] = np.clip(target, 0, cap)
            gradient = q @ x - c - nu
            worst, release = 1e-9, None
            for indices, sign in ((np.flatnonzero(status == -1), -1.0), (np.flatnonzero(status == 1), 1.0)):
                if indices.size:
                    gain = sign * gradient[indices]  # how much the objective falls per unit moved off the bound
                    i = int(np.argmax(gain))
                    if gain[i] > worst:
                        worst, release = float(gain[i]), int(indices[i])
            if release is None:
                return x
            status[release] = 0
            continue
        alpha, block, hit = 1.0, None, 0
        here = x[free]
        for moving, room, direction in ((step < -1e-300, here, -1), (step > 1e-300, cap - here, 1)):
            if moving.any():
                ratios = room[moving] / np.abs(step[moving])
                i = int(np.argmin(ratios))
                if ratios[i] < alpha:
                    alpha, block, hit = max(float(ratios[i]), 0.0), int(free[np.flatnonzero(moving)[i]]), direction
        x[free] = np.clip(here + alpha * step, 0, cap)
        if block is not None:
            x[block] = 0.0 if hit < 0 else cap
            status[block] = hit
    raise NotConverged("The optimizer did not converge.")


def _weights(x: np.ndarray) -> np.ndarray:
    x = np.where(x < 1e-12, 0.0, x)
    return x / x.sum()


# --------------------------------------------------------------------------- the portfolios


def equal_weights(n: int) -> np.ndarray:
    return np.full(n, 1 / n)


def _capped(cap: float | None) -> bool:
    """True when a cap really limits something (a cap of 100 % does not)."""
    return cap is not None and cap < 1 - 1e-12


def min_variance(cov: np.ndarray, cap: float | None = None) -> np.ndarray:
    if _capped(cap):
        return _weights(solve_capped(cov, None, cap))
    return _weights(solve_qp(cov, np.ones(len(cov))))


def top_mean(mean: np.ndarray, cap: float | None = None) -> np.ndarray:
    """The portfolio with the highest mean when no holding may exceed ``cap``: the best holdings are filled up in turn."""
    mean = np.asarray(mean, dtype=float)
    limit = 1.0 if cap is None else cap
    w, left = np.zeros(len(mean)), 1.0
    for i in np.argsort(-mean, kind="stable"):
        w[i] = min(limit, left)
        left -= w[i]
        if left <= 1e-15:
            break
    return w


def max_sharpe(mean_excess: np.ndarray, cov: np.ndarray, cap: float | None = None) -> np.ndarray | None:
    """The long-only portfolio with the highest mean excess return per unit of risk
    (``None`` when no portfolio earned more than the risk-free rate)."""
    mean = np.asarray(mean_excess, dtype=float)
    if _capped(cap):
        if float(mean @ top_mean(mean, cap)) <= 0:
            return None
        return _max_sharpe_capped(mean, cov, cap)
    top = float(np.max(mean))
    if top <= 0:
        return None
    return _weights(solve_qp(cov, mean / top))


def _max_sharpe_capped(mean: np.ndarray, cov: np.ndarray, cap: float) -> np.ndarray:
    """The best ratio under a cap, found along the frontier.

    ``w(λ)`` minimizes ``½ w'Σw − λ μ'w``. With ``m = μ'w`` and ``σ² = w'Σw`` the ratio rises with ``λ`` while
    ``σ² > λ m`` and falls when ``σ² < λ m`` (on a face of the frontier ``dσ²/dλ = 2λ dm/dλ``), so the best
    ratio is at the one ``λ`` where ``λ m − σ²`` changes sign; it is found by bisection, each step being the
    exact solution of a quadratic program.
    """
    n = len(mean)
    spread = float(mean.max() - mean.min())
    held = {"w": min_variance(cov, cap)}
    if spread <= 0:
        return held["w"]

    def at(lam: float) -> tuple[np.ndarray, float]:
        w = _weights(solve_capped(cov, lam * mean, cap, held["w"]))
        held["w"] = w
        return w, lam * float(mean @ w) - float(w @ cov @ w)

    low, high = 0.0, float(np.trace(cov)) / n / spread
    for _ in range(200):
        best, gap = at(high)
        if gap >= 0:
            break
        low, high = high, high * 2
    else:
        raise NotConverged("No best ratio was found.")
    for _ in range(100):
        mid = 0.5 * (low + high)
        w, gap = at(mid)
        if gap < 0:
            low = mid
        else:
            high, best = mid, w
        if high - low <= 1e-13 * high:
            break
    return best


def frontier(mean: np.ndarray, cov: np.ndarray, points: int = 60, cap: float | None = None) -> list[np.ndarray]:
    """Portfolios along the long-only efficient frontier, from least risk to the highest mean."""
    n = len(mean)
    ones = np.ones(n)
    spread = float(np.max(mean) - np.min(mean))
    first = min_variance(cov, cap)
    if spread <= 0 or n < 2:
        return [first]
    scale = float(np.trace(cov)) / n
    top = float(mean @ top_mean(mean, cap))

    def at(lam: float, start: np.ndarray) -> np.ndarray:
        if _capped(cap):
            return _weights(solve_capped(cov, lam * mean, cap, start))
        return _weights(solve_qp(cov, ones, lam * mean, start))

    high, w = scale / spread, first
    for _ in range(80):
        w = at(high, w)
        if float(mean @ w) >= top - 1e-9 * spread:
            break
        high *= 2
    out, w = [first], first
    for i in range(1, points + 1):
        w = at(high * (i / points) ** 2, w)
        if np.abs(w - out[-1]).max() > 1e-9:
            out.append(w)
    return out


def single_linkage_order(distance: np.ndarray) -> list[int]:
    """The leaves of the single-linkage tree of a distance matrix, left to right.

    Clusters merge in order of distance; a merged cluster gets the next number
    after the items, and of two merging clusters the one with the smaller
    number goes left (as scipy's ``linkage`` writes its rows)."""
    n = len(distance)
    if n == 1:
        return [0]
    pairs = sorted((float(distance[i, j]), i, j) for i in range(n) for j in range(i + 1, n))
    cluster = list(range(n))  # the cluster each item is in
    children: dict[int, tuple[int, int]] = {}
    next_id = n
    for _, i, j in pairs:
        ci, cj = cluster[i], cluster[j]
        if ci == cj:
            continue
        children[next_id] = (min(ci, cj), max(ci, cj))
        cluster = [next_id if c in (ci, cj) else c for c in cluster]
        next_id += 1
        if next_id == 2 * n - 1:
            break

    def leaves(node: int) -> list[int]:
        if node < n:
            return [node]
        left, right = children[node]
        return leaves(left) + leaves(right)

    return leaves(next_id - 1)


def _cluster_variance(cov: np.ndarray, items: list[int]) -> float:
    sub = cov[np.ix_(items, items)]
    w = 1 / _variances(sub)
    w /= w.sum()
    return float(max(w @ sub @ w, 1e-300))


def hrp_order(cov: np.ndarray) -> list[int]:
    """The assets in the order of the tree: similar ones next to each other."""
    sd = np.sqrt(_variances(cov))
    corr = np.clip(cov / np.outer(sd, sd), -1, 1)
    dist = np.sqrt((1 - corr) / 2)
    between = np.sqrt(((dist[:, None, :] - dist[None, :, :]) ** 2).sum(axis=2))
    return single_linkage_order(between)


def hrp(cov: np.ndarray) -> np.ndarray:
    """Hierarchical risk parity weights (López de Prado 2016)."""
    n = len(cov)
    w = np.ones(n)
    clusters = [hrp_order(cov)]
    while clusters:
        clusters = [c[a:b] for c in clusters for a, b in ((0, len(c) // 2), (len(c) // 2, len(c))) if len(c) > 1]
        for i in range(0, len(clusters), 2):
            left, right = clusters[i], clusters[i + 1]
            v_left, v_right = _cluster_variance(cov, left), _cluster_variance(cov, right)
            alpha = 1 - v_left / (v_left + v_right)
            w[left] *= alpha
            w[right] *= 1 - alpha
    return w / w.sum()


def risk_contributions(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """The share of the portfolio's risk that each holding brings: ``w_i (Σw)_i / w'Σw`` (they add up to 1).

    A holding's share can be larger than its weight (it moves with the rest) or negative (it offsets the
    others); a share is how much the variance would change per unit of weight, times the weight."""
    marginal = cov @ w
    total = float(w @ marginal)
    return np.zeros(len(w)) if total <= 0 else w * marginal / total


def equal_risk_contribution(cov: np.ndarray) -> np.ndarray:
    """The portfolio in which every holding brings the same share of the risk (Maillard, Roncalli & Teïletche 2010).

    ``y_i (Σy)_i`` equal for all ``i`` is the condition ``∇ (½ y'Σy − Σ ln y_i) = 0``: the minimum of a
    convex function on ``y > 0``, found by Newton's method with a line search that keeps ``y`` positive
    (Spinu 2013). Close to the minimum the function no longer tells two points apart in floating point: there
    the full step is taken, and the last one is when it would lower the function by less than 1e-16.
    The weights are ``y / Σy``."""
    n = len(cov)
    if n == 1:
        return np.ones(1)
    q = cov / (float(np.trace(cov)) / n)
    y = 1 / np.sqrt(_variances(q))

    def objective(v: np.ndarray) -> float:
        return 0.5 * float(v @ q @ v) - float(np.log(v).sum())

    for _ in range(200):
        gradient = q @ y - 1 / y
        direction = -np.linalg.solve(q + np.diag(1 / y**2), gradient)
        slope = float(gradient @ direction)
        t, f = 1.0, objective(y)
        while slope < -1e-8 and t > 1e-12:
            moved = y + t * direction
            if (moved > 0).all() and objective(moved) <= f + 1e-4 * t * slope:
                break
            t /= 2
        if t <= 1e-12:
            break
        y = y + t * direction
        if slope > -1e-16:
            break
    return y / y.sum()


# --------------------------------------------------------------------------- the means


def bayes_stein(mean: np.ndarray, cov: np.ndarray, t: int) -> tuple[np.ndarray, float]:
    """The means shrunk towards the mean of the least risk portfolio (Jorion 1986), and the shrinkage ``w`` in [0, 1].

    ``μ_BS = (1 − w) x̄ + w μ₀ 1`` with ``μ₀ = 1'S⁻¹x̄ / 1'S⁻¹1`` and
    ``w = (N + 2) / ((N + 2) + T (x̄ − μ₀1)' S⁻¹ (x̄ − μ₀1))``, ``S`` the sample covariance. The further the
    means lie from one another compared with what ``T`` periods can tell, the less they are shrunk."""
    n = len(mean)
    ones = np.ones(n)

    def solve(b: np.ndarray) -> np.ndarray:
        try:
            return np.linalg.solve(cov, b)
        except np.linalg.LinAlgError:
            return np.linalg.lstsq(cov, b, rcond=None)[0]

    target = float(ones @ solve(mean)) / float(ones @ solve(ones))
    gap = mean - target
    distance = float(gap @ solve(gap))
    if not math.isfinite(distance):
        return mean.copy(), 0.0
    if distance <= 0:  # all the means are equal already: the limit of the shrinkage is 1, and nothing moves
        return mean.copy(), 1.0
    shrink = (n + 2) / ((n + 2) + t * distance)
    return (1 - shrink) * mean + shrink * target, float(shrink)


def black_litterman(
    mean: np.ndarray, cov: np.ndarray, prior: np.ndarray, t: int, delta: float = RISK_AVERSION, tau: float | None = None
) -> np.ndarray:
    """The means of Black–Litterman with the sample's means as the views and what is held as the market.

    The prior is the set of returns that would make ``prior`` (today's weights) the best choice,
    ``Π = δ Σ w``, with covariance ``τΣ``. The sample means ``x̄`` are a view on every holding, with the
    covariance ``Σ/T`` they have as estimates. The posterior mean of two normal distributions is the average
    of ``Π`` and ``x̄`` weighted by their precisions, ``(Π/τ + T x̄) / (1/τ + T)``; ``τ = 1/T`` (the default)
    gives them the same weight. Written out with matrices it is
    ``[(τΣ)⁻¹ + P'Ω⁻¹P]⁻¹ [(τΣ)⁻¹Π + P'Ω⁻¹Q]`` with ``P = I``, ``Q = x̄`` and ``Ω = Σ/T``."""
    tau = 1 / t if tau is None else tau
    implied = delta * (cov @ prior)
    return (implied / tau + t * mean) / (1 / tau + t)


def expected_returns(
    excess: np.ndarray, cov: np.ndarray, how: str = SAMPLE_MEANS, prior: np.ndarray | None = None
) -> np.ndarray:
    """The mean vector the best ratio is chosen from: the sample's, Bayes–Stein's or Black–Litterman's."""
    mean = excess.mean(axis=0)
    if how == SAMPLE_MEANS:
        return mean
    if how == BAYES_STEIN:
        return bayes_stein(mean, sample_covariance(excess), len(excess))[0]
    if how == BLACK_LITTERMAN:
        if prior is None:
            raise ValueError("Black–Litterman needs the weights held now.")
        return black_litterman(mean, cov, np.asarray(prior, dtype=float), len(excess))
    raise ValueError(f"Unknown way to estimate the means: {how}")


def choose(
    strategy: str, excess: np.ndarray, method: str = SHRUNK, *, cap: float | None = None,
    returns: str = SAMPLE_MEANS, prior: np.ndarray | None = None,
) -> np.ndarray | None:
    """The weights of ``strategy`` from a sample of excess returns (``None``: no best ratio exists).

    ``cap`` limits every holding of least risk and of the best ratio (the other portfolios follow their own
    rules); ``returns`` says how the means are estimated for the best ratio, ``prior`` being the weights held
    now for Black–Litterman."""
    n = excess.shape[1]
    if strategy == EQUAL:
        return equal_weights(n)
    cov = covariance(excess, method)
    if strategy == MIN_VARIANCE:
        return min_variance(cov, cap)
    if strategy == MAX_SHARPE:
        return max_sharpe(expected_returns(excess, cov, returns, prior), cov, cap)
    if strategy == HRP:
        return hrp(cov)
    if strategy == ERC:
        return equal_risk_contribution(cov)
    raise ValueError(f"Unknown strategy: {strategy}")


# --------------------------------------------------------------------------- resampling


@dataclass(frozen=True)
class Resampled:
    mean: np.ndarray
    """The average weights over the draws (Michaud's resampled portfolio)."""
    low: np.ndarray
    high: np.ndarray
    """The 5th and 95th percentile of each weight."""
    draws: int
    """Draws in which the portfolio existed."""


def resample(
    excess: np.ndarray, strategies: Sequence[str], method: str = SHRUNK, draws: int = 200, seed: int = 20260520,
    **options,
) -> dict[str, Resampled]:
    """Each strategy's weights over ``draws`` samples of the periods drawn with replacement
    (``options``: what :func:`choose` takes besides the strategy, the sample and the covariance)."""
    rng = np.random.default_rng(seed)
    t = len(excess)
    found: dict[str, list[np.ndarray]] = {s: [] for s in strategies}
    for _ in range(draws):
        sample = excess[rng.integers(0, t, t)]
        for s in strategies:
            w = choose(s, sample, method, **options)
            if w is not None:
                found[s].append(w)
    out = {}
    for s, rows in found.items():
        if rows:
            stack = np.vstack(rows)
            out[s] = Resampled(stack.mean(axis=0), np.percentile(stack, 5, axis=0), np.percentile(stack, 95, axis=0), len(rows))
    return out


# --------------------------------------------------------------------------- out of sample


@dataclass(frozen=True)
class Walk:
    returns: np.ndarray
    """The portfolio's return in each period after the first window."""
    turnover: float
    """The mean share of the portfolio sold and bought again at a rebalancing."""
    weights: np.ndarray
    """The weights chosen last."""
    fallbacks: int = 0
    """Rebalancings at which no best ratio existed and least risk was held instead."""
    fees: float = 0.0
    """The trading costs paid over the test, as a share of the portfolio's value at each rebalancing, added up."""


def walk_forward(
    returns: np.ndarray,
    risk_free: np.ndarray,
    window: int,
    step: int,
    chooser: Callable[[np.ndarray], np.ndarray | None],
    fallback: Callable[[np.ndarray], np.ndarray] | None = None,
    cost: float = 0.0,
) -> Walk:
    """Hold what ``chooser`` picks from the ``window`` periods before each rebalancing, for ``step`` periods.

    Between rebalancings the weights drift with the returns; the turnover is
    ``½ Σ|w_new − w_drifted|``. ``cost`` is the share of every amount bought or sold that is paid in costs
    (0.002: 0.2 %), so a rebalancing costs ``cost × Σ|w_new − w_drifted|`` of the portfolio, taken off the
    return of the period that follows. The first purchase is not charged: every portfolio makes it alike.
    """
    t, n = returns.shape
    if t <= window:
        raise ValueError("The history is not longer than the window.")
    if cost < 0:
        raise ValueError("The cost cannot be negative.")
    excess = returns - risk_free[:, None]
    out = np.empty(t - window)
    held: np.ndarray | None = None
    traded, fallbacks, target, fees = [], 0, equal_weights(n), 0.0
    for start in range(window, t, step):
        sample = excess[start - window : start]
        chosen = chooser(sample)
        if chosen is None:
            fallbacks += 1
            chosen = fallback(sample) if fallback else equal_weights(n)
        target = chosen
        fee = 0.0
        if held is not None:
            moved = float(np.abs(target - held).sum())
            traded.append(0.5 * moved)
            fee = cost * moved
            fees += fee
        held = target.copy()
        for k in range(start, min(start + step, t)):
            growth = held * (1 + returns[k])
            total = float(growth.sum())
            out[k - window] = total * (1 - fee) - 1
            fee = 0.0
            held = growth / total
    return Walk(out, float(np.mean(traded)) if traded else 0.0, target, fallbacks, fees)


def sharpe(excess: np.ndarray, periods: int) -> float | None:
    """The yearly Sharpe ratio of a series of excess returns."""
    if len(excess) < 2:
        return None
    sd = float(np.std(excess, ddof=1))
    return None if sd == 0 else float(np.mean(excess)) / sd * math.sqrt(periods)


def sharpe_difference_p(a: np.ndarray, b: np.ndarray) -> float | None:
    """Two-sided p-value that two series of excess returns have the same Sharpe ratio
    (Jobson & Korkie 1981, as corrected by Memmel 2003)."""
    t = len(a)
    if t < 3 or t != len(b):
        return None
    ma, mb = float(np.mean(a)), float(np.mean(b))
    sa, sb = float(np.std(a, ddof=1)), float(np.std(b, ddof=1))
    if sa == 0 or sb == 0:
        return None
    sab = float(np.cov(a, b, ddof=1)[0, 1])
    theta = (
        2 * sa**2 * sb**2 - 2 * sa * sb * sab + 0.5 * ma**2 * sb**2 + 0.5 * mb**2 * sa**2 - ma * mb / (sa * sb) * sab**2
    ) / t
    if theta <= 0:
        return None
    z = (sb * ma - sa * mb) / math.sqrt(theta)
    return math.erfc(abs(z) / math.sqrt(2))


def _parzen(x: np.ndarray) -> np.ndarray:
    a = np.abs(x)
    return np.where(a <= 0.5, 1 - 6 * a**2 + 6 * a**3, np.where(a <= 1, 2 * (1 - a) ** 3, 0.0))


def long_run_covariance(y: np.ndarray) -> np.ndarray:
    """The covariance of the mean of the columns of ``y`` (times ``T``) when the rows are autocorrelated.

    A kernel estimate (Newey & West 1987, Andrews 1991): the autocovariances up to the bandwidth, weighted by
    the Parzen kernel, which keeps the estimate positive semi-definite. The bandwidth is Andrews' plug-in for
    that kernel, ``2.6614 (α(2) T)^(1/5)``, with ``α(2)`` from an autoregression of order 1 of every column."""
    t = len(y)
    psi = y.T @ y / t
    if t < 3:
        return psi
    den = (y[:-1] ** 2).sum(axis=0)
    rho = np.divide((y[1:] * y[:-1]).sum(axis=0), den, out=np.zeros(y.shape[1]), where=den > 0)
    rho = np.clip(rho, -0.97, 0.97)
    sigma2 = ((y[1:] - rho * y[:-1]) ** 2).sum(axis=0) / (t - 1)
    bottom = float((sigma2**2 / (1 - rho) ** 4).sum())
    alpha = float((4 * rho**2 * sigma2**2 / (1 - rho) ** 8).sum()) / bottom if bottom > 0 else 0.0
    bandwidth = 2.6614 * (alpha * t) ** 0.2
    for j in range(1, min(t - 1, int(bandwidth)) + 1):
        gamma = y[j:].T @ y[:-j] / t
        psi += float(_parzen(np.array(j / bandwidth))) * (gamma + gamma.T)
    return psi


def sharpe_difference_robust_p(
    a: np.ndarray, b: np.ndarray, block: int | None = None, draws: int = 1000, seed: int = 20260520
) -> float | None:
    """Two-sided p-value that two series of excess returns have the same Sharpe ratio, robust to autocorrelation
    and heavy tails (Ledoit & Wolf 2008, "Robust performance hypothesis testing with the Sharpe ratio").

    The statistic is ``|Δ̂| / s`` for the difference of the ratios ``Δ̂`` (with ``σ² = E r² − μ²``) and its
    standard error ``s`` by the delta method from the long-run covariance of ``(r₁ − μ₁, r₂ − μ₂,
    r₁² − γ₁, r₂² − γ₂)`` (:func:`long_run_covariance`). Its distribution when the ratios are equal is found
    by the circular block bootstrap (Politis & Romano 1992): blocks of ``block`` consecutive periods (default
    ``T^(1/3)``) are drawn with replacement; each draw gives ``|Δ̂* − Δ̂| / s*`` with ``s*`` from the
    blocks of that draw themselves (the variance of the block sums). The p-value is
    ``(1 + #{d* ≥ d}) / (1 + draws)``.
    """
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    t = len(a)
    if t < 10 or len(b) != t:
        return None

    def parts(x: np.ndarray, y: np.ndarray):
        """The ratios' difference and its gradient with respect to (μ₁, μ₂, γ₁, γ₂), along the last axis."""
        mu1, mu2, g1, g2 = x.mean(-1), y.mean(-1), (x * x).mean(-1), (y * y).mean(-1)
        v1, v2 = g1 - mu1**2, g2 - mu2**2
        with np.errstate(divide="ignore", invalid="ignore"):
            delta = mu1 / np.sqrt(v1) - mu2 / np.sqrt(v2)
            grad = np.stack([g1 / v1**1.5, -g2 / v2**1.5, -mu1 / (2 * v1**1.5), mu2 / (2 * v2**1.5)], axis=-1)
        return delta, grad, (v1 > 1e-10 * g1) & (v2 > 1e-10 * g2), (mu1, mu2, g1, g2)  # a series that does not vary has no ratio

    delta, grad, fine, (mu1, mu2, g1, g2) = parts(a, b)
    if not fine:
        return None
    var = float(grad @ long_run_covariance(np.column_stack([a - mu1, b - mu2, a * a - g1, b * b - g2])) @ grad) / t
    if var <= 0:
        return None
    observed = abs(float(delta)) / math.sqrt(var)
    block = max(1, round(t ** (1 / 3))) if block is None else max(1, min(int(block), t))
    blocks = -(-t // block)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, t, size=(draws, blocks))
    index = ((starts[:, :, None] + np.arange(block)) % t).reshape(draws, blocks * block)
    xa, xb = a[index], b[index]
    delta_s, grad_s, fine_s, (m1, m2, q1, q2) = parts(xa, xb)
    y = np.stack([xa - m1[:, None], xb - m2[:, None], xa * xa - q1[:, None], xb * xb - q2[:, None]], axis=-1)
    zeta = y.reshape(draws, blocks, block, 4).sum(axis=2) / math.sqrt(block)
    psi = np.einsum("mlj,mlk->mjk", zeta, zeta) / blocks
    with np.errstate(divide="ignore", invalid="ignore"):
        var_s = np.einsum("mj,mjk,mk->m", grad_s, psi, grad_s) / (blocks * block)
        d_s = np.abs(delta_s - delta) / np.sqrt(var_s)
    usable = fine_s & (var_s > 0) & np.isfinite(d_s)
    if not usable.any():
        return None
    return float((1 + np.count_nonzero(d_s[usable] >= observed)) / (1 + np.count_nonzero(usable)))


def max_drawdown(returns: np.ndarray) -> float:
    """The largest fall of the growth of 1 from an earlier peak, as a positive fraction."""
    index = np.concatenate([[1.0], np.cumprod(1 + returns)])
    return float(np.max(1 - index / np.maximum.accumulate(index)))
