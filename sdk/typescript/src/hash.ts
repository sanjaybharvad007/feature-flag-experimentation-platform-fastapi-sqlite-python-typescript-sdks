// Deterministic bucketing. Must produce exactly the numbers of flagd/hashing.py:
// 32-bit FNV-1a over the UTF-8 bytes, then the MurmurHash3 finaliser, modulo 10,000.
// JavaScript numbers are doubles, so 32-bit products go through Math.imul and
// results are forced back to unsigned with >>> 0.

export const BUCKETS = 10_000;

const encoder = new TextEncoder();

export function fnv1a32(data: Uint8Array): number {
  let h = 0x811c9dc5;
  for (const byte of data) {
    h ^= byte;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h >>> 0;
}

export function fmix32(input: number): number {
  let h = input >>> 0;
  h ^= h >>> 16;
  h = Math.imul(h, 0x85ebca6b) >>> 0;
  h ^= h >>> 13;
  h = Math.imul(h, 0xc2b2ae35) >>> 0;
  h ^= h >>> 16;
  return h >>> 0;
}

export function hash32(text: string): number {
  return fmix32(fnv1a32(encoder.encode(text)));
}

/** A number in [0, 10000) that depends only on the salt and the unit. */
export function bucket(salt: string, unit: string): number {
  return hash32(`${salt}:${unit}`) % BUCKETS;
}
