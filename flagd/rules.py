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
