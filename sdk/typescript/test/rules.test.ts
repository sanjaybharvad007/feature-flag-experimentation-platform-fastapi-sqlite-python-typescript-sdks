import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { conditionHolds, evaluate, same } from "../src/index.ts";
import type { Context, Evaluation, Flag } from "../src/index.ts";

const vectors = JSON.parse(readFileSync(new URL("./vectors.json", import.meta.url), "utf8")) as {
  cases: { flag: Flag; unit: string; context: Context; expected: Evaluation }[];
};

const flag = (changes: Partial<Flag> = {}): Flag => ({
  key: "f",
  enabled: true,
  salt: "f",
  variants: [
    { name: "control", weight: 50 },
    { name: "treatment", weight: 50 },
  ],
  off_variant: "control",
  overrides: {},
  rules: [],
  default_rollout: 100,
  ...changes,
});

test("every shared case gives the variant and reason the Python engine gives", () => {
  assert.ok(vectors.cases.length >= 1000);
  const reasons = new Set<string>();
  for (const c of vectors.cases) {
    assert.deepEqual(evaluate(c.flag, c.unit, c.context), c.expected);
    reasons.add(c.expected.reason.replace(/\d+/, "N"));
  }
  // the fixed set must exercise every path, or agreement on it would mean little
  for (const r of ["disabled", "override", "rule:N", "rule:N:not_in_rollout", "default", "default:not_in_rollout"]) {
    assert.ok(reasons.has(r), `no case with reason ${r}`);
  }
});

test("a disabled flag serves the off variant to everyone", () => {
  const f = flag({ enabled: false, off_variant: "treatment" });
  assert.deepEqual(evaluate(f, "u1"), { variant: "treatment", reason: "disabled", in_experiment: false });
});

test("overrides win over rules and rollout", () => {
  const f = flag({ overrides: { vip: "treatment" }, default_rollout: 0 });
  assert.deepEqual(evaluate(f, "vip"), { variant: "treatment", reason: "override", in_experiment: false });
  assert.equal(evaluate(f, "someone").reason, "default:not_in_rollout");
});

test("an override named like an Object method is not inherited", () => {
  assert.equal(evaluate(flag({ default_rollout: 0 }), "toString").reason, "default:not_in_rollout");
  assert.equal(conditionHolds({ attribute: "constructor", op: "exists", value: true }, {}), false);
});

test("raising a rollout keeps everyone who was already in", () => {
  let moved = 0;
  for (let i = 0; i < 20_000; i++) {
    const before = evaluate(flag({ default_rollout: 10 }), `u${i}`);
    const after = evaluate(flag({ default_rollout: 25 }), `u${i}`);
    if (before.in_experiment && (!after.in_experiment || after.variant !== before.variant)) moved++;
  }
  assert.equal(moved, 0);
});

test("strict equality across types", () => {
  assert.equal(same(1, 1.0), true);
  assert.equal(same(true, 1), false);
  assert.equal(same("1", 1), false);
  assert.equal(same(null, null), false);
  assert.equal(conditionHolds({ attribute: "age", op: "gt", value: 18 }, { age: "30" }), false);
  assert.equal(conditionHolds({ attribute: "plan", op: "neq", value: "pro" }, {}), true);
});

test("the split follows the weights", () => {
  const f = flag({ variants: [{ name: "a", weight: 1 }, { name: "b", weight: 3 }], off_variant: "a" });
  let b = 0;
  for (let i = 0; i < 40_000; i++) if (evaluate(f, `u${i}`).variant === "b") b++;
  assert.ok(Math.abs(b / 40_000 - 0.75) < 0.01, `share ${b / 40_000}`);
});
