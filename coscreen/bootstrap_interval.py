"""Parametric bootstrap intervals for the pooled effect of a synthesis.

The module is a third interval family alongside the Wald / modified HKSJ
intervals of ``coscreen.review_analysis`` and the likelihood-based tau-squared
intervals of ``coscreen.tau_profile_interval`` / ``coscreen.tau_q_profile_interval``.
It is a pure calculation: no data files are read.

For each of ``n_boot`` replicates every study effect is redrawn from its own
sampling distribution, ``y*_i ~ N(y_i, se_i)``, and the selected model
(``fixed`` / ``dl`` / ``reml``) is refitted on the replicate; the interval for
the pooled effect is read off the empirical distribution of the ``n_boot``
refitted pooled estimates. This is the *first-level* (within-study) parametric
bootstrap of Van den Noortgate & Onghena (2005): the resampling model is the
per-study sampling law, not the marginal random-effects law
``N(mu_hat, tau2_hat + v_i)`` used by the marginal-design variant (metafor's
bootstrapping tutorial). Consequences, documented and warned about:

- For ``model="fixed"`` the design is the textbook parametric bootstrap of the
  inverse-variance weighted mean: its first two bootstrap moments equal the
  Wald mean and standard error exactly, so the percentile interval converges
  to the Wald interval as ``n_boot`` grows.
- For random-effects models tau-squared is re-estimated in every replicate
  (DerSimonian-Laird or profile REML, truncated at zero exactly like
  ``coscreen.review_analysis``), so the bootstrap spread includes the noise of
  heterogeneity estimation.
- Because the observed study effects are frozen as the resampling centres, the
  design does *not* regenerate the between-study spread of the true effects.
  Under heterogeneity its intervals are therefore narrower than the marginal
  bootstrap, HKSJ or profile-likelihood intervals, and they target the
  conditional (studies-fixed) sampling distribution. Report them as a
  sensitivity analysis next to those intervals, not as a replacement.

A non-parametric (resample-the-studies) bootstrap was deliberately not
implemented: with one effect per study and a fixed small k it duplicates
studies, draws about 37 percent of studies zero times ((1-1/k)^k), treats the
sampling variances as attributes that travel with the resampled rows, and
produces a discrete tau-squared estimator law -- all of which misrepresent the
known sampling model that a meta-analysis provides. Only ``percentile`` and
``basic`` (pivotal / reverse-percentile, Davison & Hinkley 1997 equation 5.6)
intervals are implemented; the BCa interval is not (see the methodology
document for the reasons).
"""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Sequence
from numbers import Integral, Real

import numpy as np

from coscreen.meta_regression_model import (
    _REML_XATOL,
    _reml_needs_log_search,
    _reml_tau2_from_log,
)

MODELS = ("fixed", "dl", "reml")
INTERVAL_TYPES = ("percentile", "basic")
METHODS = {
    "percentile": "parametric_bootstrap_percentile",
    "basic": "parametric_bootstrap_basic",
}
MODEL_LABELS = {
    "fixed": "fixed-effect inverse variance",
    "dl": "DerSimonian-Laird random effects",
    "reml": "restricted maximum likelihood random effects",
}

#: Hard upper bound on ``n_boot``; protects memory and run time. Replicates are
#: processed in chunks, so peak memory stays near this bound for any k.
MAX_N_BOOT = 200_000

#: Work budget (study-replicates) for one call. ``MAX_N_BOOT`` alone does not
#: bound CPU: a replicate costs O(k) for ``fixed``/``dl`` and a full profile
#: REML optimisation for ``reml``, so k=200 with n_boot=200000 extrapolated to
#: ~107 s of a shared worker thread (F2-70). Measured cost per study-replicate
#: is ~0.03 us for fixed/dl and ~3.4 us for reml, so the two models get
#: different budgets; both still admit every ordinary request (k=10,
#: n_boot=5000 = 5e4 replicates) and the heaviest realistic REML request
#: measured here (k=800, n_boot=5000 = 4e6 replicates, ~14 s) is exactly at the
#: REML limit rather than above it.
MAX_BOOTSTRAP_WORK = 40_000_000
_BOOTSTRAP_WORK_BUDGET = {"fixed": MAX_BOOTSTRAP_WORK, "dl": MAX_BOOTSTRAP_WORK,
                          "reml": 4_000_000}

#: Degenerate-SE family guard message (same wording family as
#: ``coscreen.influence_diagnostics._RANGE_MESSAGE``): an intermediate that is
#: non-finite or has collapsed to zero cannot support inverse-variance weights,
#: and the caller gets the same 4xx contract instead of a 500.
_RANGE_MESSAGE = "study standard errors or effect scales are outside the supported numeric range"

# Bootstrap rows are processed in chunks of at most ~2e6 cells so the
# (chunk, k) intermediates stay a few tens of megabytes for any k.
_MAX_CHUNK_CELLS = 2_000_000

_INVPHI = (math.sqrt(5.0) - 1.0) / 2.0  # 1 / golden ratio, golden-section step
_REML_BOUNDARY = 1e-6  # same "fit at bracket edge" test as the house REML
_REML_MAX_ROUNDS = 40  # same bracket-doubling budget as the house REML


def _finite_floats(values: Sequence[float], label: str) -> list[float]:
    try:
        converted = list(values)
    except TypeError as exc:
        raise ValueError(f"{label} must be a sequence of finite numbers") from exc
    result = []
    for value in converted:
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
            raise ValueError(f"{label} must be a sequence of finite numbers")
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a sequence of finite numbers") from exc
        if not math.isfinite(number):
            raise ValueError(f"{label} must be a sequence of finite numbers")
        result.append(number)
    return result


def _finite_mean(values) -> float:
    """Mean of finite float data, stable when the plain reduction overflows.

    ``ndarray.mean`` is returned unchanged whenever it is finite, so ordinary
    samples keep their historical values bit for bit; the scaled fallback
    (divide by the largest magnitude, average, multiply back) runs only when
    that reduction overflowed. The mean of finite data is bounded by its
    extreme values, so the fallback result is finite again for every
    representable input; a payload that is still not finite is rejected by
    ``_ensure_finite_payload`` at the return site.
    """
    array = np.asarray(values, dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        mean = float(array.mean())
    if math.isfinite(mean):
        return mean
    scale = float(np.max(np.abs(array)))
    return scale * float(np.mean(array / scale))


def _finite_std(values, ddof: int = 0) -> float:
    """Standard deviation of finite float data, stable under overflow.

    Identical to ``np.std`` whenever that reduction is finite (the normal
    path keeps its historical bits); when the sum of squared deviations
    overflows, the computation is redone on data scaled by the largest
    magnitude, whose squared deviations are bounded by 4 and cannot
    overflow. A result still beyond the float64 range (data at the
    representation edge) is returned non-finite and rejected by
    ``_ensure_finite_payload`` at the return site.
    """
    array = np.asarray(values, dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        std = float(array.std(ddof=ddof))
    if math.isfinite(std):
        return std
    scale = float(np.max(np.abs(array)))
    with np.errstate(over="ignore", invalid="ignore"):
        return float(np.std(array / scale, ddof=ddof)) * scale


def _ensure_finite_payload(result: dict) -> None:
    """NUM-01 backstop: a success payload must carry only finite floats.

    Walks the returned structure and raises the module's range ``ValueError``
    (the same 4xx contract as the compute-point guards) if any float --
    ``np.float64`` included, it subclasses ``float`` -- is still not finite.
    The existing legal ``None`` slots (``tau2``/``tau2_boundary_fraction``
    for the fixed model, ``mc_se`` below the batch-means budget) are not
    floats and pass untouched. Without this, an extreme-but-accepted sample
    could hand the API layer a payload that strict JSON serialization
    (``json.dumps(..., allow_nan=False)``) refuses.
    """
    stack = [result]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
        elif isinstance(node, float) and not math.isfinite(node):
            raise ValueError(_RANGE_MESSAGE)


def _reml_objective_rows(y: np.ndarray, v: np.ndarray, tau2: np.ndarray) -> np.ndarray:
    """-2 profile restricted log likelihood (constants omitted), intercept only.

    Same objective as ``coscreen.meta_regression_model._profile_objective`` with
    a single-column design, re-implemented for row batches: ``tau2`` has one
    entry per replicate, so the objective is evaluated for all replicates of a
    chunk at once. Non-finite values are mapped to +inf, matching the house
    convention of rejecting candidates that overflow.
    """
    variance = v + tau2[:, None]
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        weight = 1.0 / variance
        total_w = weight.sum(axis=1)
        beta = (weight * y).sum(axis=1) / total_w
        residual = y - beta[:, None]
        value = np.log(variance).sum(axis=1) + np.log(total_w) \
            + (weight * residual**2).sum(axis=1)
    return np.where(np.isfinite(value), value, np.inf)


def _reml_tau2_rows(y: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Profile-REML tau-squared for a batch of intercept-only replications.

    The objective, variance scaling and zero-boundary check follow the scalar
    REML fit. Vectorized golden-section search replaces scalar Brent search.
    For disparate scales, compare the linear and logarithmic search results.
    Return tau-squared estimates and a validity mask for the refits.
    """
    n_rows = y.shape[0]
    scale = np.maximum(
        y.var(axis=1), max(float(np.mean(v)), float(np.max(v)))
    )
    if not np.all(np.isfinite(scale)) or np.any(scale <= 0):
        return np.zeros(n_rows), np.zeros(n_rows, dtype=bool)

    min_variance = float(np.min(v))
    tau2, objective = _reml_search_rows(y, v, scale)
    alternate_rows = np.flatnonzero(_reml_needs_log_search(scale, min_variance))
    if alternate_rows.size:
        alternate_tau2, alternate_objective = _reml_search_rows(
            y[alternate_rows], v, scale[alternate_rows], log_min_variance=math.log(min_variance)
        )
        better = alternate_objective < objective[alternate_rows]
        improved_rows = alternate_rows[better]
        tau2[improved_rows] = alternate_tau2[better]
        objective[improved_rows] = alternate_objective[better]
    return tau2, np.isfinite(objective)


def _reml_search_rows(y: np.ndarray, v: np.ndarray, scale: np.ndarray, *,
                      log_min_variance: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Search a batch in one coordinate and return estimates and objectives."""
    lo = np.zeros(y.shape[0])
    hi = (np.ones(y.shape[0]) if log_min_variance is None
          else np.logaddexp(0.0, np.log(scale) - log_min_variance))

    def to_tau2(positions: np.ndarray, indices: np.ndarray | slice = slice(None)) -> np.ndarray:
        if log_min_variance is not None:
            return _reml_tau2_from_log(positions, log_min_variance)
        return positions * scale[indices]

    active = np.arange(y.shape[0])
    for _ in range(_REML_MAX_ROUNDS):
        if active.size == 0:
            break
        a = lo[active].copy()
        b = hi[active].copy()
        x1 = b - _INVPHI * (b - a)
        x2 = a + _INVPHI * (b - a)
        f1 = _reml_objective_rows(y[active], v, to_tau2(x1, active))
        f2 = _reml_objective_rows(y[active], v, to_tau2(x2, active))
        for _ in range(200):
            if float(np.max(b - a)) < _REML_XATOL:
                break
            left = f1 <= f2
            a_new = np.where(left, a, x1)
            b_new = np.where(left, x2, b)
            x1_new = b_new - _INVPHI * (b_new - a_new)
            x2_new = a_new + _INVPHI * (b_new - a_new)
            # Golden-section bookkeeping: one interior point is always carried
            # over (with its objective value), the mirrored one is new.
            f1_new = np.where(
                left, _reml_objective_rows(y[active], v, to_tau2(x1_new, active)), f2
            )
            f2_new = np.where(left, f1, _reml_objective_rows(y[active], v, to_tau2(x2_new, active)))
            a, b, x1, x2, f1, f2 = a_new, b_new, x1_new, x2_new, f1_new, f2_new
        x_hat = (a + b) / 2
        at_edge = x_hat >= hi[active] * (1.0 - _REML_BOUNDARY)
        keep = ~at_edge
        lo[active[keep]], hi[active[keep]] = a[keep], b[keep]
        if not at_edge.any():
            break
        expand = active[at_edge]
        if log_min_variance is None:
            hi[expand] *= 10.0
        else:
            hi[expand] += math.log(10.0)
        active = expand

    tau2 = to_tau2((lo + hi) / 2)
    f_min = _reml_objective_rows(y, v, tau2)
    f_zero = _reml_objective_rows(y, v, np.zeros(y.shape[0]))
    tau2 = np.where(f_zero <= f_min, 0.0, tau2)
    valid = np.isfinite(tau2) & np.isfinite(f_min)
    return np.where(valid, tau2, 0.0), np.where(valid, np.minimum(f_zero, f_min), np.inf)


def _fit_pooled(y: np.ndarray, v: np.ndarray, model: str) -> dict:
    """Fit the selected model on one dataset (the original data).

    The formulas follow ``coscreen.review_analysis._synthesize_rows``:
    inverse-variance pooling; DerSimonian-Laird tau-squared
    ``max(0, (Q - df) / C)`` with ``C = sum(w) - sum(w^2)/sum(w)``; profile
    REML tau-squared for ``model="reml"``; pooled weights ``1/(v + tau2)``
    for both random-effects models.
    """
    # NUM-01 (2.1.6 Task 4): the pooling intermediates legitimately overflow
    # on inputs this module already accepts or rejects through its own
    # guards -- w=1/v for subnormal SEs, the Q sum for +-1e160 effects, the
    # nested profile-REML rows (np.mean/np.var) for either. The local
    # errstate is the same dynamic-scope pattern as ``_reml_objective_rows``
    # above; it only keeps the transient warning from leaking while the
    # guards below keep deciding acceptance exactly as before.
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        w = 1.0 / v
        total_w = float(w.sum())
        pooled = float(w @ y / total_w)
        q = float(w @ (y - pooled) ** 2)
        df = y.size - 1
        c = total_w - float((w**2).sum()) / total_w
        tau2 = 0.0
        if model == "dl":
            if not math.isfinite(c) or c <= 0:
                raise ValueError("sampling variances give a non-positive DerSimonian-Laird constant C")
            tau2 = max(0.0, (q - df) / c)
        elif model == "reml":
            tau2_rows, valid_rows = _reml_tau2_rows(y[None, :], v)
            if not bool(valid_rows[0]):
                raise ValueError("REML profile optimization failed on the input data")
            tau2 = float(tau2_rows[0])
        weights = w if model == "fixed" else 1.0 / (v + tau2)
        total = float(weights.sum())
        pooled = float(weights @ y / total)
    # Degenerate-SE family (shared form with influence_diagnostics F4-92):
    # F2-69 -- effect estimates of +-1e160 make Q overflow to inf, tau2=inf and
    # the weights sum to 0, so ``1/total`` raised ZeroDivisionError; F2-71 --
    # se=1e-160 squares to a subnormal, 1/v is inf and C is nan, so the summary
    # was reported as a "success". Both are legal on the write side, so the
    # guard sits at the compute point and raises the module's ValueError.
    if not all(math.isfinite(value) for value in (pooled, q, c, tau2)):
        raise ValueError(_RANGE_MESSAGE)
    if not math.isfinite(total) or total <= 0:
        raise ValueError(_RANGE_MESSAGE)
    pooled_se = math.sqrt(1.0 / total)
    return {
        "pooled": pooled,
        "pooled_se": pooled_se,
        "tau2": tau2,
        "q": q,
        "df": df,
        "c": c,
    }


def _bootstrap_pooled(
    rng: np.random.Generator,
    y: np.ndarray,
    se: np.ndarray,
    v: np.ndarray,
    model: str,
    n_boot: int,
    fit: dict,
) -> tuple[np.ndarray, np.ndarray | None, int]:
    """Draw the replicates and refit the model on each; return pooled draws.

    Rows whose refit failed numerically are excluded (counted, warned about)
    rather than silently forced into the distribution.
    """
    chunk = max(1, min(n_boot, _MAX_CHUNK_CELLS // y.size))
    keep = np.ones(n_boot, dtype=bool)
    pooled_boot = np.empty(n_boot)
    tau2_boot = np.empty(n_boot) if model != "fixed" else None
    # NUM-01 (2.1.6 Task 4): inside the accepted domain the replicate
    # intermediates can overflow (squared deviations in q_star, v + tau2_star
    # near the float64 ceiling, the nested REML rows) while the replicate as
    # a whole stays representable; failed replicates keep being counted and
    # dropped through the ok mask below. The local errstate (same pattern as
    # ``_reml_objective_rows``) only stops the transient warnings; the RNG
    # draws, their order, and every mask decision are untouched.
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        w = 1.0 / v
        total_w = float(w.sum())
        for start in range(0, n_boot, chunk):
            rows = min(chunk, n_boot - start)
            stop = start + rows
            y_star = y + rng.standard_normal((rows, y.size)) * se
            if model == "fixed":
                pooled = y_star @ w / total_w
                ok = np.isfinite(pooled)
                pooled_boot[start:stop] = pooled
            else:
                if model == "dl":
                    fixed_star = y_star @ w / total_w
                    q_star = ((y_star - fixed_star[:, None]) ** 2 * w).sum(axis=1)
                    tau2_star = np.maximum(0.0, (q_star - fit["df"]) / fit["c"])
                    ok = np.isfinite(tau2_star)
                else:
                    tau2_star, ok = _reml_tau2_rows(y_star, v)
                weights = 1.0 / (v + tau2_star[:, None])
                pooled = (weights * y_star).sum(axis=1) / weights.sum(axis=1)
                ok &= np.isfinite(pooled)
                pooled_boot[start:stop] = pooled
                tau2_boot[start:stop] = tau2_star
            keep[start:stop] = ok
    invalid = int(keep.size - np.count_nonzero(keep))
    if invalid:
        pooled_boot = pooled_boot[keep]
        if tau2_boot is not None:
            tau2_boot = tau2_boot[keep]
    return pooled_boot, tau2_boot, invalid


def _batch_mc_se(pooled_boot: np.ndarray, theta_hat: float, alpha: float,
                 interval_type: str) -> dict[str, float | None]:
    """Batch-means Monte Carlo standard errors of the two interval endpoints.

    The replicate stream is split into ten contiguous batches; the endpoint is
    recomputed inside every batch and the reported standard error is the
    batch-to-batch standard deviation divided by sqrt(number of batches).
    """
    n_batches = 10
    if pooled_boot.size < n_batches * 20:
        return {"low": None, "high": None}
    lo_quantile, hi_quantile = alpha / 2, 1.0 - alpha / 2
    lows = []
    highs = []
    for batch in np.array_split(pooled_boot, n_batches):
        q_low, q_high = np.quantile(batch, [lo_quantile, hi_quantile])
        if interval_type == "percentile":
            lows.append(q_low)
            highs.append(q_high)
        else:
            lows.append(2.0 * theta_hat - q_high)
            highs.append(2.0 * theta_hat - q_low)
    # NUM-01: batch endpoints of an accepted huge-SE sample are ~1e154 and
    # overflow the squared-deviation reduction exactly like boot_summary.sd;
    # ``_finite_std`` is identical to np.std whenever that is finite.
    se_low = float(_finite_std(lows, ddof=1) / math.sqrt(n_batches))
    se_high = float(_finite_std(highs, ddof=1) / math.sqrt(n_batches))
    return {"low": se_low, "high": se_high}


def bootstrap_pooled_interval(
    effects: Sequence[float],
    ses: Sequence[float],
    *,
    model: str,
    interval_type: str,
    n_boot: int = 5000,
    seed: int,
    level: float = 0.95,
) -> dict:
    """Return a parametric bootstrap interval for the pooled effect.

    ``effects`` are independent study effect estimates and ``ses`` their
    standard errors on one common analysis scale (log scale for ratio
    measures); at least two studies with positive, finite SEs are required.
    ``model`` selects the refitted synthesis model, ``"fixed"``, ``"dl"`` or
    ``"reml"``; ``interval_type`` selects ``"percentile"`` (quantiles of the
    bootstrap distribution) or ``"basic"`` (pivotal reflection around the
    original-data point estimate). ``n_boot`` (1 to 200000), ``seed`` and
    ``level`` in (0, 1) are validated; invalid inputs raise ``ValueError``.

    Every replicate redraws each study effect from ``N(y_i, se_i)`` and the
    selected model is refitted exactly as ``coscreen.review_analysis`` fits it
    (same pooling formulas, same DerSimonian-Laird constant, same profile REML
    objective, tau-squared truncated at zero). The returned dict carries the
    original-data fit (``point_estimate``, ``pooled_se``, ``tau2``, ``q``,
    ``q_df``, ``c_constant``), the interval (``interval`` tuple, also
    ``ci_low``/``ci_high``), the bootstrap distribution summary (``boot_summary``
    with mean, SD, extrema, median and the alpha/2, quartile and 1-alpha/2
    quantiles, so the interval can be recomputed and audited), the batch-means
    Monte Carlo standard errors of both endpoints (``mc_se``), the fraction of
    replicates whose tau-squared hit the zero boundary
    (``tau2_boundary_fraction``, random-effects models), the number of dropped
    replicates (``n_invalid_boot``), the elapsed seconds, the ``model`` and
    ``method`` identifiers, a deep copy of the inputs (``input_data``) and
    ``warnings``.
    """
    if not isinstance(model, str) or model not in MODELS:
        raise ValueError("model must be one of: fixed, dl, reml")
    if not isinstance(interval_type, str) or interval_type not in INTERVAL_TYPES:
        raise ValueError("interval_type must be one of: percentile, basic")
    if isinstance(level, bool) or not isinstance(level, Real):
        raise ValueError("level must be a number strictly between 0 and 1")
    level = float(level)
    if not math.isfinite(level) or not 0 < level < 1:
        raise ValueError("level must be a number strictly between 0 and 1")
    if isinstance(n_boot, bool) or not isinstance(n_boot, Integral):
        raise ValueError(f"n_boot must be an integer between 1 and {MAX_N_BOOT}")
    n_boot = int(n_boot)
    if not 1 <= n_boot <= MAX_N_BOOT:
        raise ValueError(f"n_boot must be an integer between 1 and {MAX_N_BOOT}")
    if isinstance(seed, bool) or not isinstance(seed, Integral):
        raise ValueError("seed must be a non-negative integer")
    seed = int(seed)
    if seed < 0:
        raise ValueError("seed must be a non-negative integer")

    y_list = _finite_floats(effects, "effects")
    se_list = _finite_floats(ses, "ses")
    if len(y_list) != len(se_list):
        raise ValueError("effects and ses must have the same length")
    k = len(y_list)
    if k < 2:
        raise ValueError("bootstrap_pooled_interval needs at least two studies")
    if any(value <= 0 for value in se_list):
        raise ValueError("ses must be positive")
    work = k * n_boot
    budget = _BOOTSTRAP_WORK_BUDGET[model]
    if work > budget:
        raise ValueError(
            f"this bootstrap needs {work} study-replicates, above the "
            f"{budget} budget for model={model}; reduce n_boot or the number of studies"
        )

    started = time.perf_counter()
    y = np.asarray(y_list, dtype=float)
    se = np.asarray(se_list, dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        v = se**2
    if not np.isfinite(v).all() or np.any(v <= 0):
        raise ValueError("squared SE values must be finite and positive")

    fit = _fit_pooled(y, v, model)
    rng = np.random.default_rng(seed)
    pooled_boot, tau2_boot, n_invalid = _bootstrap_pooled(
        rng, y, se, v, model, n_boot, fit
    )
    if pooled_boot.size < 1:
        raise RuntimeError("every bootstrap replicate failed numerically")

    alpha = 1.0 - level
    # NUM-01 (2.1.6 Task 4): for accepted huge-SE samples the summary
    # reductions are the last overflow site -- the replicate spread ~1e154
    # squares past float64 inside the np.std reduction, and the raw result
    # used to be returned as boot_summary.sd=inf, a success payload that
    # strict JSON serialization refuses. ``_finite_mean``/``_finite_std``
    # return the plain reduction bit for bit whenever it is finite and
    # rescale only an overflowed one; the errstate window covers the
    # quantile arithmetic for the same input family.
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        q_low, q_high = (float(value) for value in np.quantile(
            pooled_boot, [alpha / 2, 1 - alpha / 2], method="linear"))
        if interval_type == "percentile":
            low, high = q_low, q_high
        else:
            low, high = 2 * fit["pooled"] - q_high, 2 * fit["pooled"] - q_low

        mc_se = _batch_mc_se(pooled_boot, fit["pooled"], alpha, interval_type)
        quantile_grid = [alpha / 2, 0.25, 0.5, 0.75, 1 - alpha / 2]
        boot_summary = {
            "n_valid": int(pooled_boot.size),
            "mean": _finite_mean(pooled_boot),
            "sd": _finite_std(pooled_boot, ddof=1) if pooled_boot.size > 1 else 0.0,
            "minimum": float(pooled_boot.min()),
            "maximum": float(pooled_boot.max()),
            "median": float(np.quantile(pooled_boot, 0.5)),
            "quantiles": {f"{p:g}": float(value) for p, value in zip(quantile_grid, np.quantile(pooled_boot, quantile_grid))},
            "quantile_method": "linear",
        }

    warnings: list[str] = []
    if k < 5:
        warnings.append(
            f"Only k={k} studies: percentile bootstrap intervals are known to "
            "undercover at this k and the random-effects fitting is dominated "
            "by sampling noise; compare with the modified HKSJ interval."
        )
    elif k < 10:
        warnings.append(
            f"k={k} studies is small for bootstrap inference; treat the "
            "interval as a sensitivity analysis next to HKSJ or "
            "profile-likelihood intervals."
        )
    if mc_se["low"] is not None:
        warnings.append(
            "Monte Carlo uncertainty: with n_boot="
            f"{n_boot} the endpoints carry a batch-estimated standard error of "
            f"about {mc_se['low']:.4g} (low) and {mc_se['high']:.4g} (high); "
            "it shrinks proportionally to 1/sqrt(n_boot)."
        )
    else:
        warnings.append(
            f"n_boot={n_boot} is too small to estimate the Monte Carlo "
            "standard error of the endpoints (ten batches of 20 replicates "
            "are needed); increase n_boot before reporting the interval."
        )
    warnings.append(
        "Resampling is from N(estimate_i, SE_i) per study (first-level "
        "parametric bootstrap): the observed effects are frozen as resampling "
        "centres, so the between-study spread of true effects is not "
        "regenerated and the interval can be narrower than Wald, HKSJ or "
        "profile-likelihood intervals under heterogeneity; report it "
        "alongside those intervals."
    )
    tau2_boundary_fraction = None
    if model != "fixed" and tau2_boot is not None and tau2_boot.size:
        tau2_boundary_fraction = float(np.mean(tau2_boot == 0.0))
        estimator = "DerSimonian-Laird" if model == "dl" else "profile REML"
        warnings.append(
            f"tau-squared is re-estimated by {estimator} in every bootstrap "
            f"sample and truncated at 0 (boundary in "
            f"{100 * tau2_boundary_fraction:.1f}% of samples); with k={k} the "
            "per-replicate tau-squared estimate has k-1 degrees of freedom "
            "and is unstable."
        )
    if n_invalid:
        warnings.append(
            f"{n_invalid} of {n_boot} replicates failed numerically and were "
            "dropped from the bootstrap distribution."
        )

    elapsed = time.perf_counter() - started
    result = {
        "n_studies": k,
        "model": model,
        "model_label": MODEL_LABELS[model],
        "method": METHODS[interval_type],
        "interval_type": interval_type,
        "level": level,
        "n_boot": n_boot,
        "seed": seed,
        "point_estimate": fit["pooled"],
        "pooled_se": fit["pooled_se"],
        "tau2": fit["tau2"] if model != "fixed" else None,
        "q": fit["q"],
        "q_df": fit["df"],
        "c_constant": fit["c"],
        "interval": (low, high),
        "ci_low": low,
        "ci_high": high,
        "mc_se": mc_se,
        "boot_summary": boot_summary,
        "tau2_boundary_fraction": tau2_boundary_fraction,
        "n_invalid_boot": n_invalid,
        "seconds": elapsed,
        "input_data": copy.deepcopy({
            "effects": y_list,
            "ses": se_list,
            "model": model,
            "interval_type": interval_type,
            "n_boot": n_boot,
            "seed": seed,
            "level": level,
        }),
        "warnings": warnings,
    }
    # NUM-01 backstop: with the stable reductions above, every float in a
    # success payload is finite; anything left non-finite means the input
    # scales are not representable even after rescaling, and the caller gets
    # the module's range ValueError (4xx contract) instead of a payload that
    # breaks strict JSON serialization. Existing legal None slots pass.
    _ensure_finite_payload(result)
    return result
