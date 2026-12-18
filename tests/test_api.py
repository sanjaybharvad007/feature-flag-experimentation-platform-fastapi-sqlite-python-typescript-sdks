import pytest
from fastapi.testclient import TestClient

from flagd import api
from flagd.store import Store
from tests.conftest import ADMIN, READER, SDK, ab_flag


@pytest.fixture()
def client():
    return TestClient(api.create_app(Store()))


@pytest.fixture()
def with_flag(client):
    assert client.post("/v1/flags", json=ab_flag(), headers=ADMIN).status_code == 201
    return client


def test_create_read_list(client):
    r = client.post("/v1/flags", json=ab_flag(), headers=ADMIN)
    assert r.status_code == 201 and r.headers["etag"] == '"1"' and r.json()["flag"]["salt"] == "checkout"
    assert client.get("/v1/flags/checkout", headers=READER).json()["version"] == 1
    assert [f["flag"]["key"] for f in client.get("/v1/flags", headers=READER).json()] == ["checkout"]
    assert client.post("/v1/flags", json=ab_flag(), headers=ADMIN).status_code == 409
    assert client.get("/v1/flags/none", headers=READER).status_code == 404


def test_invalid_flag_is_422_with_the_reason(client):
    r = client.post("/v1/flags", json=ab_flag(default_rollout=150), headers=ADMIN)
    assert r.status_code == 422 and "0 to 100" in r.json()["detail"]
    assert client.get("/v1/flags", headers=READER).json() == []


@pytest.mark.parametrize("method, path, body, allowed", [
    ("post", "/v1/flags", ab_flag("x"), {"admin"}), ("patch", "/v1/flags/checkout", {"enabled": False}, {"admin"}),
    ("post", "/v1/flags/checkout/kill", None, {"admin"}), ("delete", "/v1/flags/checkout", None, {"admin"}),
    ("get", "/v1/flags", None, {"admin", "reader"}), ("get", "/v1/audit", None, {"admin", "reader"}),
    ("get", "/v1/experiments/checkout/results?metric=m", None, {"admin", "reader"}),
    ("get", "/v1/sdk/ruleset", None, {"admin", "sdk"}), ("post", "/v1/evaluate", {"flag": "checkout", "unit": "u"}, {"admin", "sdk"}),
    ("post", "/v1/exposures", [], {"admin", "sdk"}), ("post", "/v1/events", [], {"admin", "sdk"}),
])
def test_roles(method, path, body, allowed):
    for role in ("reader", "sdk", "admin"):                      # admin last: it may change or archive the flag
        client = TestClient(api.create_app(Store()))
        client.post("/v1/flags", json=ab_flag(), headers=ADMIN)
        kwargs = {"json": body} if body is not None else {}
        status = getattr(client, method)(path, headers={"x-api-key": f"{role}-key"}, **kwargs).status_code
        assert (status < 400) == (role in allowed), (role, status)
        if role not in allowed:
            assert status == 403
    assert getattr(client, method)(path, **kwargs).status_code == 401
    assert getattr(client, method)(path, headers={"x-api-key": "wrong"}, **kwargs).status_code == 401


def test_patch_with_if_match_prevents_a_lost_update(with_flag):
    c = with_flag
    assert c.patch("/v1/flags/checkout", json={"default_rollout": 10}, headers={**ADMIN, "If-Match": '"1"'}).json()["version"] == 2
    stale = c.patch("/v1/flags/checkout", json={"default_rollout": 90}, headers={**ADMIN, "If-Match": '"1"'})
    assert stale.status_code == 409 and "version 2" in stale.json()["detail"]
    assert c.get("/v1/flags/checkout", headers=READER).json()["flag"]["default_rollout"] == 10
    assert c.patch("/v1/flags/checkout", json={"default_rollout": 20}, headers=ADMIN).json()["version"] == 3      # without If-Match: last write wins
    assert c.patch("/v1/flags/checkout", json={}, headers={**ADMIN, "If-Match": "abc"}).status_code == 400
    assert c.patch("/v1/flags/none", json={}, headers=ADMIN).status_code == 404


def test_kill_switch_takes_effect_on_the_next_evaluation(with_flag):
    c = with_flag
    body = {"flag": "checkout", "unit": "u1"}
    assert c.post("/v1/evaluate", json=body, headers=SDK).json()["reason"] == "default"
    assert c.post("/v1/flags/checkout/kill", headers=ADMIN).json()["flag"]["enabled"] is False
    assert c.post("/v1/evaluate", json=body, headers=SDK).json() == {"variant": "control", "reason": "disabled", "in_experiment": False, "flag": "checkout", "version": 2}
    assert c.get("/v1/audit?key=checkout", headers=READER).json()[0]["action"] == "kill"
    assert "flagd_kills_total 1" in c.get("/metrics").text


def test_archived_flags_disappear_from_sdks(with_flag):
    c = with_flag
    assert c.delete("/v1/flags/checkout", headers=ADMIN).json()["archived"] is True
    assert c.get("/v1/sdk/ruleset", headers=SDK).json()["flags"] == {}
    assert c.post("/v1/evaluate", json={"flag": "checkout", "unit": "u"}, headers=SDK).status_code == 404
    assert c.get("/v1/flags", headers=READER).json() == [] and len(c.get("/v1/flags?include_archived=true", headers=READER).json()) == 1


def test_ruleset_etag_gives_304_until_something_changes(with_flag):
    c = with_flag
    first = c.get("/v1/sdk/ruleset", headers=SDK)
    etag = first.headers["etag"]
    assert first.json()["flags"]["checkout"]["enabled"] is True
    again = c.get("/v1/sdk/ruleset", headers={**SDK, "If-None-Match": etag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag
    c.patch("/v1/flags/checkout", json={"default_rollout": 5}, headers=ADMIN)
    changed = c.get("/v1/sdk/ruleset", headers={**SDK, "If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["etag"] != etag and changed.json()["flags"]["checkout"]["default_rollout"] == 5
    text = c.get("/metrics").text
    assert 'flagd_ruleset_requests_total{result="not_modified"} 1' in text and 'flagd_ruleset_requests_total{result="full"} 2' in text


def test_server_side_evaluation_logs_one_exposure_per_unit(with_flag):
    c = with_flag
    for _ in range(3):
        c.post("/v1/evaluate", json={"flag": "checkout", "unit": "u1", "context": {"country": "US"}}, headers=SDK)
    c.post("/v1/evaluate", json={"flag": "checkout", "unit": "u2", "log_exposure": False}, headers=SDK)
    assert sum(c.app.state.store.exposure_counts("checkout").values()) == 1


def test_units_outside_the_experiment_are_not_logged(client):
    client.post("/v1/flags", json=ab_flag(default_rollout=0, overrides={"vip": "treatment"}), headers=ADMIN)
    client.post("/v1/evaluate", json={"flag": "checkout", "unit": "vip"}, headers=SDK)
    client.post("/v1/evaluate", json={"flag": "checkout", "unit": "someone"}, headers=SDK)
    assert client.app.state.store.exposure_counts("checkout") == {}


def test_batches_and_their_limits(with_flag):
    c = with_flag
    r = c.post("/v1/exposures", json=[{"flag": "checkout", "unit": "u1", "variant": "control"}, {"flag": "checkout", "unit": "u1", "variant": "treatment"}], headers=SDK)
    assert r.json() == {"received": 2, "new": 1}
    assert c.post("/v1/events", json=[{"unit": "u1", "metric": "purchase"}, {"unit": "u1", "metric": "revenue", "value": 12.5}], headers=SDK).json() == {"received": 2}
    assert c.post("/v1/exposures", json=[{"flag": "checkout", "unit": "", "variant": "control"}], headers=SDK).status_code == 422
    assert c.post("/v1/events", json=[{"unit": "u", "metric": "m"}] * 5001, headers=SDK).status_code == 413


def test_experiment_results_end_to_end(with_flag):
    c = with_flag
    exposures, events = [], []
    for i in range(2000):
        variant = "treatment" if i % 2 else "control"
        exposures.append({"flag": "checkout", "unit": f"u{i}", "variant": variant})
        if (i // 2) % (5 if variant == "treatment" else 10) == 0:           # every 5th treatment unit, every 10th control unit
            events.append({"unit": f"u{i}", "metric": "purchase", "value": 30.0})
    c.post("/v1/exposures", json=exposures, headers=SDK)
    c.post("/v1/events", json=events, headers=SDK)
    r = c.get("/v1/experiments/checkout/results?metric=purchase", headers=READER).json()
    cmp = r["comparisons"]["treatment"]
    assert r["units"] == {"control": 1000, "treatment": 1000} and r["control"] == "control" and not r["srm"]["mismatch"]
    assert cmp["rate_a"] == 0.1 and cmp["rate_b"] == 0.2 and cmp["significant"] and cmp["ci_low"] > 0
    numeric = c.get("/v1/experiments/checkout/results?metric=purchase&binary=false", headers=READER).json()
    assert numeric["comparisons"]["treatment"]["mean_b"] == pytest.approx(6.0) and numeric["means"]["control"] == pytest.approx(3.0)
    assert c.get("/v1/experiments/checkout/results?metric=purchase&control=zzz", headers=READER).status_code == 422


def test_results_flag_a_sample_ratio_mismatch(with_flag):
    c = with_flag
    rows = [{"flag": "checkout", "unit": f"u{i}", "variant": "control" if i % 10 < 6 else "treatment"} for i in range(5000)]      # 60/40 on a 50/50 flag
    c.post("/v1/exposures", json=rows, headers=SDK)
    assert c.get("/v1/experiments/checkout/results?metric=purchase", headers=READER).json()["srm"]["mismatch"] is True


def test_sample_size_endpoint(client):
    assert 14_000 < client.get("/v1/experiments/sample-size?base_rate=0.1&relative_lift=0.1", headers=READER).json()["per_variant"] < 15_500
    assert client.get("/v1/experiments/sample-size?base_rate=0.1&relative_lift=0", headers=READER).status_code == 422


def test_health_dashboard_and_openapi(with_flag):
    c = with_flag
    assert c.get("/health").json()["ruleset_version"] == 1
    page = c.get("/dashboard")
    assert page.status_code == 200 and "/v1/flags" in page.text and "sample ratio mismatch" in page.text
    assert {"/v1/flags", "/v1/sdk/ruleset", "/v1/evaluate", "/v1/experiments/{key}/results"} <= set(c.get("/openapi.json").json()["paths"])


def test_app_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FLAGD_DB", str(tmp_path / "f.sqlite"))
    monkeypatch.setenv("FLAGD_KEYS", "s3cret=admin,abc=sdk")
    c = TestClient(api.app_from_env())
    assert c.post("/v1/flags", json=ab_flag(), headers={"x-api-key": "s3cret"}).status_code == 201
    assert c.get("/v1/sdk/ruleset", headers={"x-api-key": "abc"}).status_code == 200 and c.get("/v1/flags", headers=ADMIN).status_code == 401
    monkeypatch.setenv("FLAGD_KEYS", "x=superuser")
    with pytest.raises(ValueError):
        api.app_from_env()
