"""The statistics for reading an experiment. Standard library only (math), so results do not depend on
which numerical packages are installed; the tests compare every function with SciPy.
"""
import math


def normal_cdf(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2))


def normal_ppf(p: float) -> float:
    """Inverse normal CDF (Acklam's rational approximation, refined by one Newton step)."""
    if not 0 < p < 1:
        raise ValueError("p must be strictly between 0 and 1")
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    if p < 0.02425:
        q = math.sqrt(-2 * math.log(p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    elif p > 1 - 0.02425:
        q = math.sqrt(-2 * math.log(1 - p))
        x = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    else:
        q = p - 0.5
        r = q * q
        x = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    e = normal_cdf(x) - p
    return x - e * math.sqrt(2 * math.pi) * math.exp(x * x / 2)


def chi2_sf(x: float, k: int) -> float:
    """Upper tail of the chi-square distribution with k degrees of freedom (regularised incomplete gamma)."""
    if x <= 0:
        return 1.0
    a, x = k / 2, x / 2
    if x < a + 1:                                   # series for the lower tail
        term = total = 1 / a
        n = a
        for _ in range(1000):
            n += 1
            term *= x / n
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1 - total * math.exp(-x + a * math.log(x) - math.lgamma(a)))
    tiny = 1e-300                                   # continued fraction for the upper tail (Lentz)
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def two_proportions(conversions_a: int, n_a: int, conversions_b: int, n_b: int, alpha: float = 0.05) -> dict:
    """B against A for a yes/no metric: pooled z-test for the p-value, unpooled interval for the difference."""
    pa, pb = conversions_a / n_a, conversions_b / n_b
    pooled = (conversions_a + conversions_b) / (n_a + n_b)
    se0 = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    z = (pb - pa) / se0 if se0 > 0 else 0.0
    se = math.sqrt(pa * (1 - pa) / n_a + pb * (1 - pb) / n_b)
    half = normal_ppf(1 - alpha / 2) * se
    return {"rate_a": pa, "rate_b": pb, "difference": pb - pa, "ci_low": pb - pa - half, "ci_high": pb - pa + half,
            "relative_lift": (pb - pa) / pa if pa > 0 else None, "z": z, "p_value": 2 * (1 - normal_cdf(abs(z))), "significant": 2 * (1 - normal_cdf(abs(z))) < alpha}


def welch(values_a, values_b, alpha: float = 0.05) -> dict:
    """B against A for a numeric metric (revenue per user): Welch's unequal-variance test with a normal
    reference distribution, which is accurate at the sample sizes experiments have (thousands per arm)."""
    na, nb = len(values_a), len(values_b)
    ma, mb = sum(values_a) / na, sum(values_b) / nb
    va = sum((x - ma) ** 2 for x in values_a) / (na - 1)
    vb = sum((x - mb) ** 2 for x in values_b) / (nb - 1)
    se = math.sqrt(va / na + vb / nb)
    z = (mb - ma) / se if se > 0 else 0.0
    half = normal_ppf(1 - alpha / 2) * se
    p = 2 * (1 - normal_cdf(abs(z)))
    return {"mean_a": ma, "mean_b": mb, "difference": mb - ma, "ci_low": mb - ma - half, "ci_high": mb - ma + half,
            "relative_lift": (mb - ma) / ma if ma != 0 else None, "z": z, "p_value": p, "significant": p < alpha}


def sample_ratio_mismatch(counts: dict, weights: dict, threshold: float = 0.001) -> dict:
    """Did the variants receive the traffic shares they were configured for? A chi-square goodness-of-fit
    test. A mismatch means assignment or logging is broken and no other result should be trusted. The
    threshold is strict (0.001) because this check runs on every look at every experiment."""
    names = [n for n in weights if weights[n] > 0]
    total, weight = sum(counts.get(n, 0) for n in names), sum(weights[n] for n in names)
    if total == 0 or len(names) < 2:
        return {"chi2": 0.0, "p_value": 1.0, "mismatch": False, "expected": {n: 0.0 for n in names}}
    expected = {n: total * weights[n] / weight for n in names}
    chi2 = sum((counts.get(n, 0) - expected[n]) ** 2 / expected[n] for n in names)
    p = chi2_sf(chi2, len(names) - 1)
    return {"chi2": chi2, "p_value": p, "mismatch": p < threshold, "expected": expected}


def sample_size(base_rate: float, relative_lift: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """Units per variant needed to detect a relative lift in a conversion rate with a two-sided test."""
    p1, p2 = base_rate, base_rate * (1 + relative_lift)
    if not (0 < p1 < 1 and 0 < p2 < 1 and p1 != p2):
        raise ValueError("rates must be strictly between 0 and 1 and different")
    za, zb = normal_ppf(1 - alpha / 2), normal_ppf(power)
    pooled = (p1 + p2) / 2
    n = (za * math.sqrt(2 * pooled * (1 - pooled)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / (p2 - p1) ** 2
    return math.ceil(n)


def analyse(data: dict, weights: dict, control: str, binary: bool = True, alpha: float = 0.05) -> dict:
    """data: {variant: [one value per exposed unit]}. Compares every other variant with the control."""
    counts = {name: len(values) for name, values in data.items()}
    out = {"control": control, "units": counts, "srm": sample_ratio_mismatch(counts, weights), "comparisons": {},
           "means": {name: (sum(values) / len(values) if values else None) for name, values in data.items()}}
    base = data.get(control, [])
    for name, values in data.items():
        if name == control or len(values) < 2 or len(base) < 2:
            continue
        if binary:
            out["comparisons"][name] = two_proportions(sum(1 for v in base if v > 0), len(base), sum(1 for v in values if v > 0), len(values), alpha)
        else:
            out["comparisons"][name] = welch(base, values, alpha)
    return out
