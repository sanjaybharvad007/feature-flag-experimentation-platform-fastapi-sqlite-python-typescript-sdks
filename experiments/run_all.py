"""Run every measurement reported in the README and write results/*.json.

    python experiments/run_all.py             # everything (about 6 minutes on two cores; bucketing is most of it)
    python experiments/run_all.py statistics  # one experiment

The cross-language experiment needs Node.js 22.18 or newer.
"""
import hashlib
import json
import pathlib
import shutil
import statistics as pystats
import subprocess
import sys
import tempfile
import time

import httpx
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flagd import api, hashing, rules, stats, vectors      # noqa: E402
from flagd.client import Client                             # noqa: E402
from flagd.store import Store                               # noqa: E402
from tests.conftest import LiveServer, ab_flag              # noqa: E402

RESULTS = ROOT / "results"
ADMIN = {"x-api-key": "admin-key"}


def save(name, obj):
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(obj, indent=1))
    print(f"wrote results/{name}.json", flush=True)


def murmur3_32(data: bytes, seed: int = 0) -> int:
    """MurmurHash3 x86 32-bit, for comparison only."""
    m, h, n = 0xFFFFFFFF, seed, len(data)
    for i in range(0, n - n % 4, 4):
        k = int.from_bytes(data[i:i + 4], "little")
        k = (k * 0xCC9E2D51) & m
        k = ((k << 15) | (k >> 17)) & m
        k = (k * 0x1B873593) & m
        h ^= k
        h = ((h << 13) | (h >> 19)) & m
        h = (h * 5 + 0xE6546B64) & m
    tail = data[n - n % 4:]
    if tail:
        k = int.from_bytes(tail, "little")
        k = (k * 0xCC9E2D51) & m
        k = ((k << 15) | (k >> 17)) & m
        k = (k * 0x1B873593) & m
        h ^= k
    return hashing.fmix32(h ^ n)
