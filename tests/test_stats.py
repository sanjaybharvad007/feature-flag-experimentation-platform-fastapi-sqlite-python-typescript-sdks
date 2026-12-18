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
