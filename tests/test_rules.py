import pytest
from hypothesis import given, settings, strategies as st

from flagd import rules, vectors
from flagd.rules import FlagError, condition_holds, evaluate, validate
from tests.conftest import ab_flag


def flag(**changes):
    return validate(ab_flag(**changes))


def test_validation_fills_defaults():
    f = validate({"key": "x", "variants": [{"name": "on", "weight": 1}]})
    assert f == {"key": "x", "enabled": False, "salt": "x", "description": "", "variants": [{"name": "on", "weight": 1}], "off_variant": "on",
                 "overrides": {}, "rules": [], "default_rollout": 0}


@pytest.mark.parametrize("bad, message", [
    ({"key": "has space", "variants": [{"name": "a", "weight": 1}]}, "key"),
    ({"key": "x", "variants": []}, "at least one"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}, {"name": "a", "weight": 1}]}, "different"),
    ({"key": "x", "variants": [{"name": "a", "weight": 0}]}, "all be zero"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1.5}]}, "whole number"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "off_variant": "b"}, "off_variant"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "overrides": {"u": "zzz"}}, "override"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "default_rollout": 101}, "0 to 100"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "rules": [{"conditions": []}]}, "at least one condition"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "rules": [{"conditions": [{"attribute": "c", "op": "like", "value": 1}]}]}, "unknown operator"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "rules": [{"conditions": [{"attribute": "c", "op": "in", "value": "US"}]}]}, "needs a list"),
    ({"key": "x", "variants": [{"name": "a", "weight": 1}], "rules": [{"conditions": [{"attribute": "c", "op": "gt", "value": "5"}]}]}, "needs a number"),
])
def test_validation_rejects_with_a_useful_message(bad, message):
    with pytest.raises(FlagError, match=message):
        validate(bad)


def test_disabled_flag_serves_the_off_variant():
    assert evaluate(flag(enabled=False, off_variant="treatment"), "u1") == {"variant": "treatment", "reason": "disabled", "in_experiment": False}


def test_override_beats_everything_but_the_kill_switch():
    f = flag(overrides={"vip": "treatment"}, default_rollout=0)
    assert evaluate(f, "vip") == {"variant": "treatment", "reason": "override", "in_experiment": False}
    assert evaluate(flag(enabled=False, overrides={"vip": "treatment"}), "vip")["reason"] == "disabled"


def test_first_matching_rule_wins():
    f = flag(default_rollout=0, rules=[{"conditions": [{"attribute": "country", "op": "eq", "value": "US"}], "rollout": 100},
                                       {"conditions": [{"attribute": "plan", "op": "eq", "value": "pro"}], "rollout": 0}])
    assert evaluate(f, "u1", {"country": "US", "plan": "pro"})["reason"] == "rule:0"
    assert evaluate(f, "u1", {"country": "DE", "plan": "pro"})["reason"] == "rule:1:not_in_rollout"
    assert evaluate(f, "u1", {"country": "DE"})["reason"] == "default:not_in_rollout"


def test_all_conditions_of_a_rule_must_hold():
    f = flag(default_rollout=0, rules=[{"conditions": [{"attribute": "country", "op": "eq", "value": "US"}, {"attribute": "age", "op": "gte", "value": 18}], "rollout": 100}])
    assert evaluate(f, "u", {"country": "US", "age": 18})["reason"] == "rule:0"
    assert evaluate(f, "u", {"country": "US", "age": 17})["reason"] == "default:not_in_rollout"


@pytest.mark.parametrize("op, value, context, expected", [
    ("eq", "US", {"a": "US"}, True), ("eq", "US", {"a": "us"}, False), ("eq", 1, {"a": 1.0}, True), ("eq", 1, {"a": True}, False), ("eq", "1", {"a": 1}, False),
    ("neq", "US", {"a": "DE"}, True), ("neq", "US", {}, True), ("neq", "US", {"a": None}, True), ("neq", "US", {"a": "US"}, False),
    ("in", ["US", "CA"], {"a": "CA"}, True), ("in", ["US"], {}, False), ("in", [1], {"a": True}, False),
    ("not_in", ["US"], {"a": "DE"}, True), ("not_in", ["US"], {}, True), ("not_in", ["US"], {"a": "US"}, False),
    ("gt", 18, {"a": 19}, True), ("gt", 18, {"a": 18}, False), ("gte", 18, {"a": 18}, True), ("lt", 18, {"a": 17.5}, True), ("lte", 18, {"a": 18}, True),
    ("gt", 18, {"a": "30"}, False), ("gt", 0, {"a": True}, False), ("gt", 18, {}, False),
    ("contains", "@corp", {"a": "x@corp.example"}, True), ("contains", "x", {"a": 5}, False), ("starts_with", "x@", {"a": "x@corp"}, True), ("starts_with", "corp", {"a": "x@corp"}, False),
    ("exists", True, {"a": 0}, True), ("exists", True, {}, False), ("exists", False, {}, True), ("exists", False, {"a": None}, True), ("exists", True, {"a": ""}, True),
])
def test_operators(op, value, context, expected):
    assert condition_holds({"attribute": "a", "op": op, "value": value}, context) is expected


def test_rollout_share_is_what_was_asked_for():
    for percent in (1, 10, 50):
        f = flag(default_rollout=percent)
        share = sum(evaluate(f, f"u{i}")["in_experiment"] for i in range(50_000)) / 50_000
        assert abs(share - percent / 100) < 0.006


def test_fractional_percentages():
    f = flag(default_rollout=0.5)
    assert 150 < sum(evaluate(f, f"u{i}")["in_experiment"] for i in range(50_000)) < 350
    assert not any(evaluate(flag(default_rollout=0), f"u{i}")["in_experiment"] for i in range(2000))
    assert all(evaluate(flag(default_rollout=100), f"u{i}")["in_experiment"] for i in range(2000))


def test_split_follows_the_weights():
    f = flag(variants=[{"name": "a", "weight": 1}, {"name": "b", "weight": 3}], off_variant="a")
    share = sum(evaluate(f, f"u{i}")["variant"] == "b" for i in range(40_000)) / 40_000
    assert abs(share - 0.75) < 0.01


def test_a_zero_weight_variant_is_never_served():
    f = flag(variants=[{"name": "a", "weight": 0}, {"name": "b", "weight": 1}, {"name": "c", "weight": 0}], off_variant="a")
    assert {evaluate(f, f"u{i}")["variant"] for i in range(5000)} == {"b"}


@settings(max_examples=200)
@given(st.text(min_size=1, max_size=20), st.floats(0, 100), st.floats(0, 100))
def test_raising_the_rollout_never_removes_or_moves_anyone(unit, p1, p2):
    low, high = sorted((p1, p2))
    before, after = evaluate(flag(default_rollout=low), unit), evaluate(flag(default_rollout=high), unit)
    if before["in_experiment"]:
        assert after["in_experiment"] and after["variant"] == before["variant"]


def test_rollout_and_variant_are_independent():
    """If one hash decided both, the first 10% of a rollout would all get the same variant. Checked over many
    flags, because any single flag can be a few standard errors off by chance (the README reports one at 4.3)."""
    z = []
    for k in range(30):
        f = flag(key=f"exp-{k}", default_rollout=10)
        results = [evaluate(f, f"u{i}") for i in range(20_000)]
        variants = [r["variant"] for r in results if r["in_experiment"]]
        z.append((variants.count("treatment") / len(variants) - 0.5) / (0.5 / len(variants) ** 0.5))
    assert max(abs(x) for x in z) < 4 and (sum(x * x for x in z) / len(z)) ** 0.5 < 1.35


def test_two_flags_split_the_same_users_differently():
    a, b = flag(key="exp-a"), flag(key="exp-b")
    same = sum(evaluate(a, f"u{i}")["variant"] == evaluate(b, f"u{i}")["variant"] for i in range(20_000)) / 20_000
    assert abs(same - 0.5) < 0.02


def test_the_same_salt_gives_the_same_split():
    """Deliberate: two flags that must move together can share a salt."""
    a, b = flag(key="exp-a", salt="shared"), flag(key="exp-b", salt="shared")
    assert all(evaluate(a, f"u{i}")["variant"] == evaluate(b, f"u{i}")["variant"] for i in range(2000))


def test_generated_vectors_cover_every_reason():
    cases = vectors.generate(200)["cases"]
    reasons = {c["expected"]["reason"].split(":")[0] + (":not_in_rollout" if c["expected"]["reason"].endswith("not_in_rollout") else "") for c in cases}
    assert reasons == {"disabled", "override", "rule", "rule:not_in_rollout", "default", "default:not_in_rollout"}
    assert all(evaluate(c["flag"], c["unit"], c["context"]) == c["expected"] for c in cases)
