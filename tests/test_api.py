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
