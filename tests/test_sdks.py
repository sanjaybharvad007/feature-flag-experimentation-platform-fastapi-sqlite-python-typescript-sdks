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


def test_kill_switch_reaches_a_polling_sdk(live):
    http = admin(live)
    http.post("/v1/flags", json=ab_flag())
    sdk = Client(live.url, "sdk-key", poll_seconds=0.05).start()
    assert sdk.evaluate("checkout", "u1")["reason"] == "default"
    http.post("/v1/flags/checkout/kill")
    deadline = time.time() + 3
    while sdk.evaluate("checkout", "u1")["reason"] != "disabled" and time.time() < deadline:
        time.sleep(0.01)
    assert sdk.evaluate("checkout", "u1") == {"variant": "control", "reason": "disabled", "in_experiment": False}
    sdk.close()


def test_sdk_survives_an_outage_and_delivers_afterwards(live):
    admin(live).post("/v1/flags", json=ab_flag())
    sdk = Client(live.url, "sdk-key", timeout=0.5)
    sdk.refresh()
    before = {f"u{i}": sdk.variant("checkout", f"u{i}") for i in range(50)}
    sdk.track("u1", "purchase", 9.0)
    good = sdk._http
    sdk._http = httpx.Client(base_url="http://127.0.0.1:9", headers={"x-api-key": "sdk-key"}, timeout=0.3)      # nothing listens there
    assert sdk.refresh() is False and sdk.flush() is False
    assert {f"u{i}": sdk.variant("checkout", f"u{i}") for i in range(50)} == before                              # still answering
    assert sdk.stats["refresh_errors"] == 1 and sdk.stats["flush_errors"] >= 1
    sdk._http = good                                                                                             # the service is back
    assert sdk.flush() is True
    assert sum(live.store.exposure_counts("checkout").values()) == 50 and live.store.experiment_data("checkout", "purchase")
    sdk.close()
