import threading

import pytest

from flagd.rules import FlagError
from flagd.store import Conflict, NotFound, Store
from tests.conftest import ab_flag


def test_create_read_and_versions():
    s = Store()
    created = s.create(ab_flag(), "alice")
    assert created["version"] == 1 and created["flag"]["salt"] == "checkout" and not created["archived"]
    with pytest.raises(Conflict):
        s.create(ab_flag(), "bob")
    with pytest.raises(NotFound):
        s.get("nope")


def test_update_merges_and_bumps_the_version():
    s = Store()
    s.create(ab_flag(), "alice")
    updated = s.update("checkout", {"default_rollout": 25}, "bob")
    assert updated["version"] == 2 and updated["flag"]["default_rollout"] == 25 and updated["flag"]["variants"][1]["name"] == "treatment"


def test_optimistic_locking_stops_a_lost_update():
    s = Store()
    s.create(ab_flag(), "alice")
    s.update("checkout", {"default_rollout": 10}, "alice", expected_version=1)
    with pytest.raises(Conflict, match="version 2, not 1"):
        s.update("checkout", {"default_rollout": 90}, "bob", expected_version=1)        # bob read version 1 before alice's change
    assert s.get("checkout")["flag"]["default_rollout"] == 10
