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
