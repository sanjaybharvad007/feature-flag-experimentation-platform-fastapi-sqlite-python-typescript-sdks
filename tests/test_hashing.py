import numpy as np
from hypothesis import given, strategies as st
from scipy import stats as sps

from flagd import hashing


def test_fnv1a_published_values():
    assert hashing.fnv1a32(b"") == 0x811C9DC5
    assert hashing.fnv1a32(b"a") == 0xE40C292C
    assert hashing.fnv1a32(b"foobar") == 0xBF9CF968


def test_known_values_shared_with_the_typescript_sdk():
    assert hashing.hash32("hello") == 2290972270 and hashing.bucket("a", "b") == 9259


@given(st.text(), st.text())
def test_bucket_is_deterministic_and_in_range(salt, unit):
    b = hashing.bucket(salt, unit)
    assert 0 <= b < hashing.BUCKETS and b == hashing.bucket(salt, unit)


def test_buckets_are_uniform_for_sequential_ids():
    """Sequential ids are the hard case: they differ only in their last characters."""
    counts = np.bincount([hashing.bucket("flag", f"user-{i}") // 100 for i in range(200_000)], minlength=100)
    assert sps.chisquare(counts).pvalue > 0.001


def test_two_salts_are_independent():
    """Being in the first half for one flag says nothing about the other flag."""
    a = np.array([hashing.bucket("flag-a", f"u{i}") < 5000 for i in range(100_000)])
    b = np.array([hashing.bucket("flag-b", f"u{i}") < 5000 for i in range(100_000)])
    table = [[np.sum(a & b), np.sum(a & ~b)], [np.sum(~a & b), np.sum(~a & ~b)]]
    assert sps.chi2_contingency(table)[1] > 0.001


def test_the_finaliser_changes_every_output_bit_about_half_the_time():
    """Avalanche: flipping one input bit should flip each output bit with probability near one half."""
    rng = np.random.default_rng(0)
    flips = np.zeros(32)
    trials = 2000
    for x in rng.integers(0, 2 ** 32, trials):
        bit = int(rng.integers(0, 32))
        diff = hashing.fmix32(int(x)) ^ hashing.fmix32(int(x) ^ (1 << bit))
        flips += [(diff >> k) & 1 for k in range(32)]
    assert np.all(np.abs(flips / trials - 0.5) < 0.06)


def test_unicode_is_hashed_as_utf8():
    assert hashing.hash32("é") == hashing.fmix32(hashing.fnv1a32(b"\xc3\xa9")) != hashing.hash32("e")
