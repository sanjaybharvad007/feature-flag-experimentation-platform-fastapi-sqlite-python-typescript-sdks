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
