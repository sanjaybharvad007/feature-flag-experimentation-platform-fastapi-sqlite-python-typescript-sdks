"""Deterministic bucketing.

A unit (usually a user id) is mapped to one of 10,000 buckets by hashing
"salt:unit". The function must be:

  * identical in every SDK, bit for bit (the TypeScript SDK implements the
    same arithmetic; a test compares the two on shared vectors);
  * uniform, so that "10%" means 10%;
  * independent between salts, so that two experiments do not put the same
    users in treatment.

The hash is 32-bit FNV-1a over the UTF-8 bytes, followed by the MurmurHash3
finaliser. FNV-1a alone mixes its last bytes poorly into the high bits; the
finaliser fixes that, and the README measures the difference.
"""

BUCKETS = 10_000
_MASK = 0xFFFFFFFF


def fnv1a32(data: bytes) -> int:
    h = 0x811C9DC5
    for byte in data:
        h ^= byte
        h = (h * 0x01000193) & _MASK
    return h
