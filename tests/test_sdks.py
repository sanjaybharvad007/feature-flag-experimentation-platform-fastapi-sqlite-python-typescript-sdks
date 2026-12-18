"""The Python SDK against the live service, and the TypeScript SDK against both."""
import json
import subprocess
import time

import httpx
import pytest

from flagd import rules, vectors
from flagd.client import Client
from tests.conftest import ADMIN, READER, TS, ab_flag


def admin(live):
    return httpx.Client(base_url=live.url, headers=ADMIN)


def test_python_sdk_loads_rules_and_polls_cheaply(live):
    admin(live).post("/v1/flags", json=ab_flag())
    sdk = Client(live.url, "sdk-key")
    assert sdk.variant("checkout", "u1", default="fallback") == "fallback"          # nothing loaded yet
    assert sdk.refresh() is True and sdk.refresh() is False
    assert sdk.variant("checkout", "u1") in ("control", "treatment") and sdk.variant("unknown-flag", "u1", default="x") == "x"
    assert sdk.stats == {"refreshes": 1, "not_modified": 1, "refresh_errors": 0, "flush_errors": 0, "defaults_served": 2}
    sdk.close()


def test_python_sdk_decisions_equal_the_servers(live):
    admin(live).post("/v1/flags", json=ab_flag(default_rollout=30, rules=[{"conditions": [{"attribute": "country", "op": "eq", "value": "US"}], "rollout": 80}]))
    sdk = Client(live.url, "sdk-key")
    sdk.refresh()
    http = httpx.Client(base_url=live.url, headers={"x-api-key": "sdk-key"})
    for i in range(150):
        context = {"country": "US" if i % 3 else "DE"}
        server = http.post("/v1/evaluate", json={"flag": "checkout", "unit": f"u{i}", "context": context, "log_exposure": False}).json()
        assert sdk.evaluate("checkout", f"u{i}", context) == {k: server[k] for k in ("variant", "reason", "in_experiment")}
    sdk.close()
