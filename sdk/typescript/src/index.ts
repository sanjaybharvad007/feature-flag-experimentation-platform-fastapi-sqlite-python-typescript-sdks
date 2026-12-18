export { BUCKETS, bucket, hash32 } from "./hash.ts";
export { evaluate, conditionHolds, pickVariant, inRollout, same } from "./rules.ts";
export type { Flag, Rule, Condition, Context, Evaluation, Value } from "./rules.ts";
export { Client } from "./client.ts";
export type { ClientOptions } from "./client.ts";
