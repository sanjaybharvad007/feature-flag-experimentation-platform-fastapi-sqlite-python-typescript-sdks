"""Every statistical function against SciPy, and the properties an experimenter relies on."""
import math

import numpy as np
import pytest
from scipy import stats as sps

from flagd import stats


@pytest.mark.parametrize("p", [1e-9, 0.001, 0.025, 0.2, 0.5, 0.8, 0.975, 0.999, 1 - 1e-9])
def test_normal_ppf_matches_scipy(p):
    assert stats.normal_ppf(p) == pytest.approx(sps.norm.ppf(p), abs=1e-9)


@pytest.mark.parametrize("z", [-8, -1.96, 0, 0.5, 3, 6])
def test_normal_cdf_matches_scipy(z):
    assert stats.normal_cdf(z) == pytest.approx(sps.norm.cdf(z), rel=1e-12)


@pytest.mark.parametrize("x, k", [(0.01, 1), (3.84, 1), (5.99, 2), (30, 5), (2, 9), (100, 3), (50, 60)])
def test_chi2_sf_matches_scipy(x, k):
    assert stats.chi2_sf(x, k) == pytest.approx(sps.chi2.sf(x, k), rel=1e-9)


def test_two_proportions_matches_a_hand_calculation_and_scipy():
    r = stats.two_proportions(100, 1000, 130, 1000)
    pooled = 230 / 2000
    z = 0.03 / math.sqrt(pooled * (1 - pooled) * 2 / 1000)
    assert r["z"] == pytest.approx(z) and r["p_value"] == pytest.approx(2 * sps.norm.sf(z)) and r["relative_lift"] == pytest.approx(0.3)
    chi2, p, _, _ = sps.chi2_contingency([[100, 900], [130, 870]], correction=False)       # the z-test squared is this chi-square test
    assert r["p_value"] == pytest.approx(p) and r["z"] ** 2 == pytest.approx(chi2)
    assert r["ci_low"] < 0.03 < r["ci_high"] and r["significant"]


def test_two_proportions_no_difference():
    r = stats.two_proportions(50, 500, 50, 500)
    assert r["z"] == 0 and r["p_value"] == pytest.approx(1.0) and not r["significant"] and r["ci_low"] < 0 < r["ci_high"]


def test_welch_matches_scipy_at_experiment_sizes():
    rng = np.random.default_rng(0)
    a, b = rng.exponential(10, 4000), rng.exponential(11, 5000)
    r, ref = stats.welch(list(a), list(b)), sps.ttest_ind(b, a, equal_var=False)
    assert r["z"] == pytest.approx(ref.statistic) and r["p_value"] == pytest.approx(ref.pvalue, rel=0.02)
    assert r["difference"] == pytest.approx(b.mean() - a.mean())


def test_srm_passes_a_fair_split_and_catches_a_broken_one():
    fair = stats.sample_ratio_mismatch({"control": 5040, "treatment": 4960}, {"control": 50, "treatment": 50})
    assert not fair["mismatch"] and fair["p_value"] == pytest.approx(sps.chisquare([5040, 4960]).pvalue)
    broken = stats.sample_ratio_mismatch({"control": 5300, "treatment": 4700}, {"control": 50, "treatment": 50})
    assert broken["mismatch"] and broken["p_value"] < 1e-6


def test_srm_respects_unequal_weights_and_ignores_zero_weight_variants():
    r = stats.sample_ratio_mismatch({"a": 900, "b": 100}, {"a": 90, "b": 10, "c": 0})
    assert not r["mismatch"] and r["expected"] == {"a": 900.0, "b": 100.0}
    assert stats.sample_ratio_mismatch({}, {"a": 1, "b": 1})["p_value"] == 1.0


def test_sample_size_against_the_textbook_formula_and_its_own_power():
    n = stats.sample_size(0.10, 0.10)
    assert 14_000 < n < 15_500                                    # the well-known "about 14,750 per arm" for 10% -> 11%
    rng = np.random.default_rng(1)
    hits = sum(stats.two_proportions(int(rng.binomial(n, 0.10)), n, int(rng.binomial(n, 0.11)), n)["significant"] for _ in range(1000))
    assert 0.76 < hits / 1000 < 0.84                              # designed for 80% power


def test_sample_size_grows_as_the_effect_shrinks():
    assert stats.sample_size(0.1, 0.05) > 3.5 * stats.sample_size(0.1, 0.10)
    with pytest.raises(ValueError):
        stats.sample_size(0.1, 0.0)


def test_false_positive_rate_of_an_a_a_test_is_alpha():
    rng = np.random.default_rng(2)
    hits = sum(stats.two_proportions(int(rng.binomial(5000, 0.1)), 5000, int(rng.binomial(5000, 0.1)), 5000)["significant"] for _ in range(2000))
    assert 0.035 < hits / 2000 < 0.065


def test_confidence_interval_covers_the_truth_95_percent_of_the_time():
    rng = np.random.default_rng(3)
    covered = 0
    for _ in range(2000):
        r = stats.two_proportions(int(rng.binomial(4000, 0.10)), 4000, int(rng.binomial(4000, 0.12)), 4000)
        covered += r["ci_low"] <= 0.02 <= r["ci_high"]
    assert 0.935 < covered / 2000 < 0.965


def test_analyse_compares_each_variant_with_the_control():
    data = {"control": [0] * 900 + [1] * 100, "b": [0] * 870 + [1] * 130, "c": [0] * 500 + [3.0] * 500}
    out = stats.analyse(data, {"control": 1, "b": 1, "c": 1}, "control")
    assert set(out["comparisons"]) == {"b", "c"} and out["comparisons"]["b"]["rate_b"] == 0.13 and out["units"] == {"control": 1000, "b": 1000, "c": 1000}
    numeric = stats.analyse(data, {"control": 1, "b": 1, "c": 1}, "control", binary=False)
    assert numeric["comparisons"]["c"]["mean_b"] == 1.5 and numeric["means"]["control"] == 0.1


def test_analyse_with_too_little_data():
    out = stats.analyse({"control": [1], "b": []}, {"control": 1, "b": 1}, "control")
    assert out["comparisons"] == {} and out["means"]["b"] is None
