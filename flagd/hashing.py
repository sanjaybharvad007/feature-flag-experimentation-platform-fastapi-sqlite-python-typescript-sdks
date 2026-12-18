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


def fmix32(h: int) -> int:
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & _MASK
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & _MASK
    h ^= h >> 16
    return h


def hash32(text: str) -> int:
    return fmix32(fnv1a32(text.encode("utf-8")))


def bucket(salt: str, unit: str) -> int:
    """A number in [0, 10000) that depends only on the salt and the unit."""
    return hash32(f"{salt}:{unit}") % BUCKETS


def bucket_unmixed(salt: str, unit: str) -> int:
    """FNV-1a without the finaliser. Not used for flags; kept to measure why the finaliser is there."""
    return fnv1a32(f"{salt}:{unit}".encode("utf-8")) % BUCKETS
