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


def random_flag(rng: random.Random, i: int) -> dict:
    n = rng.randint(1, 4)
    variants = [{"name": f"v{j}", "weight": rng.choice([0, 1, 1, 2, 5, 33, 50, 997])} for j in range(n)]
    if sum(v["weight"] for v in variants) == 0:
        variants[0]["weight"] = 1
    percent = lambda: rng.choice([0, 100, 50, 10, 1, 0.5, 0.01, 12.345, 99.99, 33.335, round(rng.uniform(0, 100), rng.randint(0, 3))])
    flag = {"key": f"flag-{i}", "enabled": rng.random() < 0.9, "salt": rng.choice([f"flag-{i}", "shared-salt", "sält-ü", ""]) or f"flag-{i}", "variants": variants,
            "off_variant": rng.choice(variants)["name"], "overrides": {u: rng.choice(variants)["name"] for u in rng.sample(UNITS, k=rng.randint(0, 2))},
            "rules": [{"conditions": [random_condition(rng) for _ in range(rng.randint(1, 3))], "rollout": percent()} for _ in range(rng.randint(0, 3))],
            "default_rollout": percent()}
    return rules.validate(flag)


def random_context(rng: random.Random) -> dict:
    context = {}
    for attribute in ATTRIBUTES:
        roll = rng.random()
        if roll < 0.7:
            context[attribute] = rng.choice(VALUES[attribute])
        elif roll < 0.78:
            context[attribute] = None
        elif roll < 0.86:
            context[attribute] = rng.choice([1, "1", True, "US", 30, [1, 2]])           # the wrong type on purpose
    return context


def generate(n: int, seed: int = 0) -> dict:
    rng = random.Random(seed)
    cases = []
    for i in range(n):
        flag = random_flag(rng, i)
        for _ in range(5):
            unit = rng.choice(UNITS) if rng.random() < 0.3 else f"u{rng.randrange(10 ** 9)}"
            context = random_context(rng)
            cases.append({"flag": flag, "unit": unit, "context": context, "expected": rules.evaluate(flag, unit, context)})
    texts = UNITS + [f"u{rng.randrange(10 ** 9)}" for _ in range(50)] + ["hello", "héllo wörld", "日本語", "\u0000", "a" * 1000]
    return {"hashes": [{"text": t, "hash32": hashing.hash32(t), "bucket": hashing.bucket("salt", t)} for t in texts], "cases": cases}


if __name__ == "__main__":
    json.dump(generate(int(sys.argv[1]) if len(sys.argv) > 1 else 400, int(sys.argv[2]) if len(sys.argv) > 2 else 0), sys.stdout, ensure_ascii=False, separators=(",", ":"))
