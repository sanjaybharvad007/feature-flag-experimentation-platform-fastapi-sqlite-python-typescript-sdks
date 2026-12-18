"""Random flags, units and contexts with the results the Python engine gives for them.

The TypeScript SDK is run on the same cases and must return the same variant and the same reason every
time. A small fixed set is committed with the TypeScript tests; the Python test suite generates a large
fresh one and checks it through Node.

    python -m flagd.vectors 400 > sdk/typescript/test/vectors.json
"""
import json
import random
import sys

from . import hashing, rules

ATTRIBUTES = ["country", "plan", "age", "beta", "version", "email", "ünïcode"]
VALUES = {"country": ["US", "CA", "DE", "IN", "日本"], "plan": ["free", "pro", "team"], "age": [17, 18, 30, 65, 30.5], "beta": [True, False],
          "version": [1, 2, 10, 2.5], "email": ["a@example.com", "b@corp.example", "ß@münchen.example"], "ünïcode": ["naïve", "😀 smile", ""]}
UNITS = ["user-1", "user-2", "42", "", "ünï-ß", "😀", "a:b:c", "x" * 200]


def random_condition(rng: random.Random) -> dict:
    attribute = rng.choice(ATTRIBUTES + ["missing"])
    pool = VALUES.get(attribute, ["x", 1, True])
    op = rng.choice(rules.OPERATORS)
    if op in ("in", "not_in"):
        value = rng.sample(pool, k=rng.randint(0, min(3, len(pool)))) + rng.sample([1, "1", True], k=rng.randint(0, 2))
    elif op in ("gt", "gte", "lt", "lte"):
        value = rng.choice([0, 18, 30, 2.5, -1])
    elif op in ("contains", "starts_with"):
        value = rng.choice(["a", "@", "example", "ü", "😀", "", "U"])
    elif op == "exists":
        value = rng.choice([True, False])
    else:
        value = rng.choice(pool + [1, "1", True, False])
    return {"attribute": attribute, "op": op, "value": value}
