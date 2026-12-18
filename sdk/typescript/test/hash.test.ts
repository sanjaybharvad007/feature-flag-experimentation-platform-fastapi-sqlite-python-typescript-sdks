import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { BUCKETS, bucket, hash32 } from "../src/index.ts";
import { fmix32, fnv1a32 } from "../src/hash.ts";

const vectors = JSON.parse(readFileSync(new URL("./vectors.json", import.meta.url), "utf8")) as {
  hashes: { text: string; hash32: number; bucket: number }[];
};

test("FNV-1a matches the published test values", () => {
  const bytes = (s: string) => new TextEncoder().encode(s);
  assert.equal(fnv1a32(bytes("")), 0x811c9dc5);
  assert.equal(fnv1a32(bytes("a")), 0xe40c292c);
  assert.equal(fnv1a32(bytes("foobar")), 0xbf9cf968);
});

test("the finaliser maps zero to zero and stays within 32 bits", () => {
  assert.equal(fmix32(0), 0);
  for (const x of [1, 0x7fffffff, 0x80000000, 0xffffffff]) {
    const h = fmix32(x);
    assert.ok(Number.isInteger(h) && h >= 0 && h <= 0xffffffff);
  }
});

test("hashes equal the Python implementation on every shared vector", () => {
  assert.ok(vectors.hashes.length > 50);
  for (const v of vectors.hashes) {
    assert.equal(hash32(v.text), v.hash32, `hash32(${JSON.stringify(v.text.slice(0, 20))})`);
    assert.equal(bucket("salt", v.text), v.bucket);
  }
});

test("buckets are in range and roughly uniform", () => {
  const counts = new Array<number>(10).fill(0);
  for (let i = 0; i < 100_000; i++) {
    const b = bucket("flag", `user-${i}`);
    assert.ok(b >= 0 && b < BUCKETS);
    counts[Math.floor(b / 1000)]!++;
  }
  for (const c of counts) assert.ok(Math.abs(c - 10_000) < 500, `decile count ${c}`);
});
