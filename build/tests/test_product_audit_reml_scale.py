"""Independent REML checks for a study with much larger sampling variance."""

import math
from statistics import NormalDist

import numpy as np
import pytest
from scipy.optimize import brentq, minimize_scalar
from scipy.stats import chi2

from coscreen import review_analysis
from coscreen.bootstrap_interval import bootstrap_pooled_interval
from coscreen.db import init_db, upsert_articles
from coscreen.meta_regression_model import profile_reml_tau2
from coscreen.models import Article
from coscreen.tau_profile_interval import profile_likelihood_tau2_interval


EFFECTS = np.array([-1.0, 1.0, 0.1])
SES = np.array([0.1, 0.1, 1e8])
VARIANCES = SES**2


def _contrast_objective(tau2, effects=EFFECTS):
    # With v1=v2, the contrasts y1-y2 and y3-(y1+y2)/2 are independent.
    # Their marginal Gaussian likelihood is the intercept-only REML likelihood.
    d12 = effects[0] - effects[1]
    d3 = effects[2] - (effects[0] + effects[1]) / 2
    v12 = 2 * (VARIANCES[0] + tau2)
    v3 = VARIANCES[2] + VARIANCES[0] / 2 + 1.5 * tau2
    return math.log(v12) + d12**2 / v12 + math.log(v3) + d3**2 / v3


def _contrast_minimum(effects=EFFECTS):
    d12 = effects[0] - effects[1]
    d3 = effects[2] - (effects[0] + effects[1]) / 2

    def score(tau2):
        v12 = 2 * (VARIANCES[0] + tau2)
        v3 = VARIANCES[2] + VARIANCES[0] / 2 + 1.5 * tau2
        return 2 * (1 - d12**2 / v12) / v12 + 1.5 * (1 - d3**2 / v3) / v3

    return brentq(score, 0.0, 10.0, xtol=1e-14) if score(0) < 0 else 0.0


def _expected_pooled(tau2, effects=EFFECTS):
    weights = [1.0 / (variance + tau2) for variance in VARIANCES]
    total = math.fsum(weights)
    pooled = math.fsum(weight * effect for weight, effect in zip(weights, effects)) / total
    return pooled, math.sqrt(1 / total)


def test_saved_effects_reml_keeps_small_variance_solution(tmp_path):
    db = tmp_path / "studies.db"
    init_db(db)
    study_ids = ["S1", "S2", "S3"]
    upsert_articles(db, [Article(zotero_key=key, title=key) for key in study_ids], [])
    for key, effect, se in zip(study_ids, EFFECTS, SES):
        review_analysis.save_study(db, key, key, [key])
        review_analysis.save_effect(db, key, "A vs B", "outcome", "post", "MD",
                                    float(effect), float(se), key)

    result = review_analysis.synthesize(db, "A vs B", "outcome", "post", "MD", "random_reml")
    expected_tau2 = _contrast_minimum()
    expected_mean, expected_se = _expected_pooled(expected_tau2)
    critical = NormalDist().inv_cdf(.975)
    assert result["tau2"] == pytest.approx(expected_tau2, rel=2e-7)
    assert result["pooled"] == pytest.approx(expected_mean, abs=1e-10)
    assert result["ci_low"] == pytest.approx(expected_mean - critical * expected_se, rel=2e-7)
    assert result["ci_high"] == pytest.approx(expected_mean + critical * expected_se, rel=2e-7)


def test_seeded_reml_bootstrap_refits_original_and_replicates():
    seed, n_boot = 281, 80
    expected_tau2 = _contrast_minimum()
    draws = EFFECTS + np.random.default_rng(seed).standard_normal((n_boot, len(EFFECTS))) * SES
    estimates = [_contrast_minimum(row) for row in draws]
    pooled = [_expected_pooled(tau2, row)[0] for tau2, row in zip(estimates, draws)]
    expected_ci = np.quantile(pooled, [.025, .975])

    result = bootstrap_pooled_interval(EFFECTS, SES, model="reml", interval_type="percentile",
                                       n_boot=n_boot, seed=seed)
    assert result["tau2"] == pytest.approx(expected_tau2, rel=2e-7)
    assert result["n_invalid_boot"] == 0
    assert result["tau2_boundary_fraction"] == sum(tau2 == 0 for tau2 in estimates) / n_boot
    assert result["interval"] == pytest.approx(expected_ci, abs=1e-9)


@pytest.mark.parametrize("unit", [1e-40, 1.0, 1e40])
def test_profile_limits_resolve_both_sides_of_the_small_variance_minimum(unit):
    expected_tau2 = _contrast_minimum()
    cutoff = _contrast_objective(expected_tau2) + chi2.ppf(.95, df=1)
    lower = brentq(lambda tau2: _contrast_objective(tau2) - cutoff, 0, expected_tau2)
    upper = brentq(lambda tau2: _contrast_objective(tau2) - cutoff, expected_tau2, 2000)

    result = profile_likelihood_tau2_interval(EFFECTS * unit, VARIANCES * unit**2)
    assert result["estimate"] / unit**2 == pytest.approx(expected_tau2, rel=2e-7)
    assert result["lower"] / unit**2 == pytest.approx(lower, rel=2e-7)
    assert result["upper"] / unit**2 == pytest.approx(upper, rel=2e-7)


def test_both_reml_searches_keep_the_better_of_two_profile_minima():
    effects = np.array([-159.675988, -165.649142, 313.564104, 365.260547])
    variances = np.array([0.034410825, 0.00008326118, 28974.5134, 34688.3060])
    # The likelihood of the contrasts against y4 eliminates the common mean and
    # locates both minima independently from either profile implementation.
    differences = effects[:3] - effects[3]

    def objective(tau2):
        covariance = np.diag(variances[:3] + tau2) + (variances[3] + tau2)
        return np.linalg.slogdet(covariance)[1] + differences @ np.linalg.solve(covariance, differences)

    low = minimize_scalar(objective, bounds=(1, 100), method="bounded")
    high = minimize_scalar(objective, bounds=(1e4, 1e5), method="bounded")
    assert low.success and high.success and low.fun - high.fun > 2.7

    scalar, _ = profile_reml_tau2(effects, variances)
    boot = bootstrap_pooled_interval(effects, np.sqrt(variances), model="reml",
                                     interval_type="percentile", n_boot=12, seed=31)
    assert scalar == pytest.approx(high.x, rel=2e-7)
    assert boot["tau2"] == pytest.approx(high.x, rel=2e-7)
