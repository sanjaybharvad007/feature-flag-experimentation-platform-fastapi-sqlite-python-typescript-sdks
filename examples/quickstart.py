"""Create a flag, roll it out, run an experiment and read the result, in one process.

    python examples/quickstart.py
"""
import pathlib
import random
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import httpx                                             # noqa: E402

from flagd import api                                    # noqa: E402
from flagd.client import Client                          # noqa: E402
from tests.conftest import LiveServer                    # noqa: E402

with LiveServer(api.create_app()) as live:
    admin = httpx.Client(base_url=live.url, headers={"x-api-key": "admin-key"})
    created = admin.post("/v1/flags", json={
        "key": "new-checkout", "description": "One-page checkout", "enabled": True,
        "variants": [{"name": "control", "weight": 50}, {"name": "treatment", "weight": 50}],
        "overrides": {"qa-tester": "treatment"},
        "rules": [{"conditions": [{"attribute": "country", "op": "in", "value": ["US", "CA"]}], "rollout": 100}],
        "default_rollout": 0}).json()
    print(f"created {created['flag']['key']} at version {created['version']}")

    sdk = Client(live.url, "sdk-key")
    sdk.refresh()
    for unit, context in (("qa-tester", {}), ("alice", {"country": "US"}), ("bob", {"country": "US"}), ("chloé", {"country": "FR"})):
        r = sdk.evaluate("new-checkout", unit, context)
        print(f"  {unit:10s} {str(context):20s} -> {r['variant']:9s} ({r['reason']})")

    rng = random.Random(1)
    for i in range(8000):                                 # simulated traffic: treatment converts at 13%, control at 10%
        variant = sdk.variant("new-checkout", f"user-{i}", {"country": "US"})
        if rng.random() < (0.13 if variant == "treatment" else 0.10):
            sdk.track(f"user-{i}", "purchase")
    sdk.flush()

    result = admin.get("/v1/experiments/new-checkout/results?metric=purchase").json()
    c = result["comparisons"]["treatment"]
    print(f"\nunits: {result['units']}, sample ratio mismatch: {result['srm']['mismatch']}")
    print(f"conversion {100 * c['rate_a']:.1f}% -> {100 * c['rate_b']:.1f}%, difference {100 * c['ci_low']:.1f} to {100 * c['ci_high']:.1f} points, p = {c['p_value']:.4f}")

    stale = admin.patch("/v1/flags/new-checkout", json={"default_rollout": 50}, headers={"If-Match": '"0"'})
    print(f"\nan edit based on an old version: {stale.status_code} {stale.json()['detail']}")
    admin.post("/v1/flags/new-checkout/kill")
    sdk.refresh()
    print("after the kill switch:", sdk.evaluate("new-checkout", "alice", {"country": "US"}))
    print("audit:", [(a["action"], a["version"]) for a in admin.get("/v1/audit").json()])
    sdk.close()
