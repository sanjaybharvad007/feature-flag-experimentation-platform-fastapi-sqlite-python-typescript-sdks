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


def validate(flag: dict) -> dict:
    """Check a flag definition and fill defaults. Raises FlagError with a message a person can act on."""
    if not isinstance(flag, dict):
        raise FlagError("a flag is a JSON object")
    key = flag.get("key")
    if not isinstance(key, str) or not key or len(key) > 64 or not all(ch.isalnum() or ch in "-_." for ch in key):
        raise FlagError("key: 1 to 64 letters, digits, '-', '_' or '.'")
    variants = flag.get("variants")
    if not isinstance(variants, list) or len(variants) < 1:
        raise FlagError("variants: at least one")
    names = []
    for v in variants:
        if not isinstance(v, dict) or not isinstance(v.get("name"), str) or not v["name"]:
            raise FlagError("each variant needs a name")
        w = v.get("weight")
        if not isinstance(w, int) or isinstance(w, bool) or w < 0 or w > 1_000_000:
            raise FlagError(f"variant {v['name']!r}: weight must be a whole number from 0 to 1,000,000")
        names.append(v["name"])
    if len(set(names)) != len(names):
        raise FlagError("variant names must be different")
    if sum(v["weight"] for v in variants) <= 0:
        raise FlagError("variant weights must not all be zero")
    out = {"key": key, "enabled": bool(flag.get("enabled", False)), "salt": flag.get("salt") or key, "description": str(flag.get("description", ""))[:500],
           "variants": [{"name": v["name"], "weight": v["weight"]} for v in variants], "off_variant": flag.get("off_variant", names[0]),
           "overrides": dict(flag.get("overrides") or {}), "rules": [], "default_rollout": flag.get("default_rollout", 0)}
    if not isinstance(out["salt"], str) or len(out["salt"]) > 128:
        raise FlagError("salt: a string of at most 128 characters")
    if out["off_variant"] not in names:
        raise FlagError(f"off_variant {out['off_variant']!r} is not one of the variants")
    for unit, name in out["overrides"].items():
        if name not in names:
            raise FlagError(f"override for {unit!r}: {name!r} is not one of the variants")

    def percent(value, where):
        if _number(value) is None or not 0 <= value <= 100:
            raise FlagError(f"{where}: rollout must be a number from 0 to 100")
        return value

    out["default_rollout"] = percent(out["default_rollout"], "default_rollout")
    for i, rule in enumerate(flag.get("rules") or []):
        if not isinstance(rule, dict) or not isinstance(rule.get("conditions"), list) or not rule["conditions"]:
            raise FlagError(f"rule {i}: needs at least one condition")
        conditions = []
        for c in rule["conditions"]:
            if not isinstance(c, dict) or not isinstance(c.get("attribute"), str) or not c["attribute"]:
                raise FlagError(f"rule {i}: each condition needs an attribute")
            if c.get("op") not in OPERATORS:
                raise FlagError(f"rule {i}: unknown operator {c.get('op')!r}; use one of {', '.join(OPERATORS)}")
            if c["op"] in ("in", "not_in") and not isinstance(c.get("value"), list):
                raise FlagError(f"rule {i}: {c['op']} needs a list")
            if c["op"] in ("gt", "gte", "lt", "lte") and _number(c.get("value")) is None:
                raise FlagError(f"rule {i}: {c['op']} needs a number")
            if c["op"] in ("contains", "starts_with") and not isinstance(c.get("value"), str):
                raise FlagError(f"rule {i}: {c['op']} needs a string")
            conditions.append({"attribute": c["attribute"], "op": c["op"], "value": c.get("value")})
        out["rules"].append({"conditions": conditions, "rollout": percent(rule.get("rollout", 100), f"rule {i}")})
    return out
