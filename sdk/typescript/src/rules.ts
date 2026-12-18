// Flag evaluation. The same rules, in the same order, as flagd/rules.py; the
// cross-language test evaluates thousands of random flags in both and compares.

import { BUCKETS, bucket } from "./hash.ts";

export type Value = string | number | boolean | null | Value[];
export type Context = Record<string, Value | undefined>;

export interface Condition {
  attribute: string;
  op: "eq" | "neq" | "in" | "not_in" | "gt" | "gte" | "lt" | "lte" | "contains" | "starts_with" | "exists";
  value?: Value;
}

export interface Rule {
  conditions: Condition[];
  rollout: number;
}

export interface Flag {
  key: string;
  enabled: boolean;
  salt: string;
  variants: { name: string; weight: number }[];
  off_variant: string;
  overrides?: Record<string, string>;
  rules?: Rule[];
  default_rollout?: number;
}

export interface Evaluation {
  variant: string;
  reason: string;
  in_experiment: boolean;
}

/** Equality that means the same in every SDK language: true is not 1, "1" is not 1. */
export function same(a: Value | undefined, b: Value | undefined): boolean {
  if (typeof a === "boolean" || typeof b === "boolean") return typeof a === "boolean" && typeof b === "boolean" && a === b;
  if (typeof a === "number" && typeof b === "number") return a === b;
  return typeof a === "string" && typeof b === "string" && a === b;
}

export function conditionHolds(condition: Condition, context: Context): boolean {
  const { op } = condition;
  const expected = condition.value;
  const actual = Object.prototype.hasOwnProperty.call(context, condition.attribute) ? context[condition.attribute] : undefined;
  const present = actual !== undefined && actual !== null;
  const list = Array.isArray(expected) ? expected : [];
  if (op === "exists") return present === Boolean(expected);
  if (op === "neq") return !present || !same(actual, expected);
  if (op === "not_in") return !present || !list.some((e) => same(actual, e));
  if (!present) return false;
  if (op === "eq") return same(actual, expected);
  if (op === "in") return list.some((e) => same(actual, e));
  if (op === "gt" || op === "gte" || op === "lt" || op === "lte") {
    if (typeof actual !== "number" || typeof expected !== "number") return false;
    return op === "gt" ? actual > expected : op === "gte" ? actual >= expected : op === "lt" ? actual < expected : actual <= expected;
  }
  if (op === "contains" || op === "starts_with") {
    if (typeof actual !== "string" || typeof expected !== "string") return false;
    return op === "contains" ? actual.includes(expected) : actual.startsWith(expected);
  }
  return false;
}

export function pickVariant(flag: Flag, unit: string): string {
  const total = flag.variants.reduce((sum, v) => sum + v.weight, 0);
  const point = bucket(`${flag.salt}:variant`, unit) * total;
  let cumulative = 0;
  for (const v of flag.variants) {
    cumulative += v.weight;
    if (point < cumulative * BUCKETS) return v.name;
  }
  return flag.variants[flag.variants.length - 1]!.name;
}

export function inRollout(flag: Flag, unit: string, percent: number): boolean {
  return bucket(`${flag.salt}:rollout`, unit) < Math.floor(percent * 100 + 0.5);
}

export function evaluate(flag: Flag, unit: string, context: Context = {}): Evaluation {
  if (!flag.enabled) return { variant: flag.off_variant, reason: "disabled", in_experiment: false };
  const overrides = flag.overrides ?? {};
  if (Object.prototype.hasOwnProperty.call(overrides, unit)) {
    return { variant: overrides[unit]!, reason: "override", in_experiment: false };
  }
  const rules = flag.rules ?? [];
  for (let i = 0; i < rules.length; i++) {
    const rule = rules[i]!;
    if (rule.conditions.every((c) => conditionHolds(c, context))) {
      if (inRollout(flag, unit, rule.rollout)) return { variant: pickVariant(flag, unit), reason: `rule:${i}`, in_experiment: true };
      return { variant: flag.off_variant, reason: `rule:${i}:not_in_rollout`, in_experiment: false };
    }
  }
  if (inRollout(flag, unit, flag.default_rollout ?? 0)) return { variant: pickVariant(flag, unit), reason: "default", in_experiment: true };
  return { variant: flag.off_variant, reason: "default:not_in_rollout", in_experiment: false };
}
