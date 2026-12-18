// Evaluate every case in a vectors file with this SDK and print the results as JSON.
// Used by the Python test suite:  node test/crosscheck.ts cases.json > results.json
import { readFileSync } from "node:fs";
import { bucket, evaluate, hash32 } from "../src/index.ts";
import type { Context, Flag } from "../src/index.ts";

const path = process.argv[2];
if (!path) throw new Error("usage: node test/crosscheck.ts <vectors.json>");
const vectors = JSON.parse(readFileSync(path, "utf8")) as {
  hashes: { text: string }[];
  cases: { flag: Flag; unit: string; context: Context }[];
};
const started = performance.now();
const results = vectors.cases.map((c) => evaluate(c.flag, c.unit, c.context));
const milliseconds = performance.now() - started;
process.stdout.write(
  JSON.stringify({
    hashes: vectors.hashes.map((h) => ({ hash32: hash32(h.text), bucket: bucket("salt", h.text) })),
    results,
    evaluations: results.length,
    milliseconds,
  }),
);
