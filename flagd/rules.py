"""Flag evaluation: a pure function from (flag, context) to (variant, reason).

A flag is a plain dictionary (it is stored and shipped to SDKs as JSON):

    {"key": "new-checkout", "enabled": true, "salt": "new-checkout",
     "variants": [{"name": "control", "weight": 50}, {"name": "treatment", "weight": 50}],
     "off_variant": "control",
     "overrides": {"user-42": "treatment"},
     "rules": [{"conditions": [{"attribute": "country", "op": "in", "value": ["US", "CA"]}],
                "rollout": 20}],
     "default_rollout": 0}

Evaluation order, first match wins:

  1. flag disabled                      -> off_variant, reason "disabled"
  2. the unit has an override           -> that variant, reason "override"
  3. the first rule whose conditions all hold:
       unit inside the rule's rollout   -> a variant by weight, reason "rule:<index>"
       outside it                       -> off_variant, reason "rule:<index>:not_in_rollout"
  4. no rule matched: default_rollout, the same way, reasons "default" / "default:not_in_rollout"

Two independent hashes are used. "Is this unit in the rollout?" hashes
"<salt>:rollout"; "which variant?" hashes "<salt>:variant". Raising a rollout
from 10% to 20% therefore keeps the first 10% in and never moves anybody
between variants.
"""
from .hashing import BUCKETS, bucket

OPERATORS = ("eq", "neq", "in", "not_in", "gt", "gte", "lt", "lte", "contains", "starts_with", "exists")


class FlagError(ValueError):
    """The flag definition is not valid."""


def _number(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def same(a, b) -> bool:
    """Equality that means the same in every SDK language: true is not 1, "1" is not 1, 1 is 1.0."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _number(a) is not None and _number(b) is not None:
        return a == b
    return isinstance(a, str) and isinstance(b, str) and a == b


def condition_holds(condition: dict, context: dict) -> bool:
    """One comparison. A missing attribute fails every operator except neq, not_in and exists=false."""
    op, expected = condition["op"], condition.get("value")
    present = condition["attribute"] in context and context[condition["attribute"]] is not None
    actual = context.get(condition["attribute"])
    if op == "exists":
        return present == bool(expected)
    if op == "neq":
        return not present or not same(actual, expected)
    if op == "not_in":
        return not present or not any(same(actual, e) for e in expected)
    if not present:
        return False
    if op == "eq":
        return same(actual, expected)
    if op == "in":
        return any(same(actual, e) for e in expected)
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _number(actual), _number(expected)
        if a is None or b is None:            # numbers only: comparing "10" with 9 as text would be a silent bug
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op in ("contains", "starts_with"):
        if not isinstance(actual, str) or not isinstance(expected, str):
            return False
        return expected in actual if op == "contains" else actual.startswith(expected)
    return False


def pick_variant(flag: dict, unit: str) -> str:
    """A variant chosen by weight from the unit's variant bucket."""
    total = sum(v["weight"] for v in flag["variants"])
    point = bucket(flag["salt"] + ":variant", unit) * total       # compare in integers: bucket/10000 < cumulative/total
    cumulative = 0
    for v in flag["variants"]:
        cumulative += v["weight"]
        if point < cumulative * BUCKETS:
            return v["name"]
    return flag["variants"][-1]["name"]


def in_rollout(flag: dict, unit: str, percent: float) -> bool:
    # floor(x + 0.5), not round(): Python rounds halves to even and JavaScript rounds them up
    return bucket(flag["salt"] + ":rollout", unit) < int(percent * 100 + 0.5)


def evaluate(flag: dict, unit: str, context: dict = None) -> dict:
    """{"variant": ..., "reason": ..., "in_experiment": bool}. in_experiment is true only when the variant
    came from a random split, which is when an exposure should be logged for analysis."""
    context = context or {}
    off = {"variant": flag["off_variant"], "in_experiment": False}
    if not flag["enabled"]:
        return dict(off, reason="disabled")
    override = flag.get("overrides", {}).get(unit)
    if override is not None:
        return {"variant": override, "reason": "override", "in_experiment": False}
    for i, rule in enumerate(flag.get("rules", [])):
        if all(condition_holds(c, context) for c in rule["conditions"]):
            if in_rollout(flag, unit, rule["rollout"]):
                return {"variant": pick_variant(flag, unit), "reason": f"rule:{i}", "in_experiment": True}
            return dict(off, reason=f"rule:{i}:not_in_rollout")
    if in_rollout(flag, unit, flag.get("default_rollout", 0)):
        return {"variant": pick_variant(flag, unit), "reason": "default", "in_experiment": True}
    return dict(off, reason="default:not_in_rollout")
