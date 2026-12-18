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


def test_a_client_that_never_reached_the_service_serves_defaults():
    sdk = Client("http://127.0.0.1:9", "sdk-key", timeout=0.3)
    assert sdk.refresh() is False and sdk.variant("checkout", "u1", default="control") == "control" and sdk.evaluate("checkout", "u1") is None


def test_full_experiment_through_the_python_sdk(live):
    import random
    admin(live).post("/v1/flags", json=ab_flag())
    sdk = Client(live.url, "sdk-key", flush_at=1000)
    sdk.refresh()
    rng = random.Random(0)
    for i in range(6000):
        variant = sdk.variant("checkout", f"user-{i}")
        sdk.variant("checkout", f"user-{i}")                               # asking twice must not double-count
        if rng.random() < (0.10 if variant == "control" else 0.14):
            sdk.track(f"user-{i}", "purchase", 25.0)
    sdk.close()
    r = httpx.get(live.url + "/v1/experiments/checkout/results?metric=purchase", headers=READER).json()
    assert sum(r["units"].values()) == 6000 and not r["srm"]["mismatch"]
    cmp = r["comparisons"]["treatment"]
    assert cmp["significant"] and cmp["ci_low"] < 0.04 < cmp["ci_high"] and 0.08 < cmp["rate_a"] < 0.12


def run_node(node, *args, **kwargs):
    return subprocess.run([node, *args], cwd=TS, capture_output=True, text=True, timeout=120, **kwargs)


def test_typescript_unit_tests_pass(node):
    out = run_node(node, "--test", "test/hash.test.ts", "test/rules.test.ts", "test/client.test.ts")
    assert out.returncode == 0, out.stdout[-2000:]
    assert "# fail 0" in out.stdout and "# pass 14" in out.stdout


def test_committed_vectors_are_what_the_python_engine_produces():
    """If the engine changes, the vector file the TypeScript tests use must be regenerated."""
    committed = json.loads((TS / "test" / "vectors.json").read_text())
    assert committed == json.loads(json.dumps(vectors.generate(200)))


def test_typescript_and_python_agree_on_fresh_random_cases(node, tmp_path):
    """Not the committed vectors: 20,000 new cases generated now, evaluated by Node, compared one by one."""
    fresh = vectors.generate(4000, seed=int(time.time()))
    (tmp_path / "cases.json").write_text(json.dumps(fresh))
    out = run_node(node, "test/crosscheck.ts", str(tmp_path / "cases.json"))
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout)
    assert got["evaluations"] == 20_000
    assert got["hashes"] == [{"hash32": h["hash32"], "bucket": h["bucket"]} for h in fresh["hashes"]]
    wrong = [(c, g) for c, g in zip(fresh["cases"], got["results"]) if c["expected"] != g]
    assert not wrong, wrong[:2]


def test_typescript_client_against_the_live_python_service(node, live):
    flag = ab_flag(default_rollout=40, rules=[{"conditions": [{"attribute": "country", "op": "eq", "value": "US"}], "rollout": 100}])
    admin(live).post("/v1/flags", json=flag)
    out = run_node(node, "test/e2e.ts", live.url, "sdk-key", "checkout")
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout)
    assert got["loaded"] is True and got["again"] is False and got["flushed"] is True and got["stats"]["notModified"] == 1
    stored = rules.validate(flag)
    expected = {f"ts-user-{i}": rules.evaluate(stored, f"ts-user-{i}", {"country": "US" if i % 2 else "DE"}) for i in range(2000)}
    assert got["assignments"] == {u: e["variant"] for u, e in expected.items()}
    exposed = sum(e["in_experiment"] for e in expected.values())
    assert sum(live.store.exposure_counts("checkout").values()) == exposed > 1000                # the exposures the TypeScript client sent
    data = live.store.experiment_data("checkout", "purchase")
    assert sum(v > 0 for values in data.values() for v in values) == sum(expected[f"ts-user-{i}"]["in_experiment"] for i in range(0, 2000, 10))
