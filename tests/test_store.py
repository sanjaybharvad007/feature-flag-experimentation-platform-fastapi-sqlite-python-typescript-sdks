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


def test_an_invalid_update_changes_nothing():
    s = Store()
    s.create(ab_flag(), "alice")
    before = (s.get("checkout"), s.ruleset_version(), len(s.audit()))
    with pytest.raises(FlagError):
        s.update("checkout", {"default_rollout": 500}, "bob")
    assert (s.get("checkout"), s.ruleset_version(), len(s.audit())) == before


def test_the_key_cannot_be_changed_by_an_update():
    s = Store()
    s.create(ab_flag(), "alice")
    assert s.update("checkout", {"key": "other"}, "bob")["flag"]["key"] == "checkout"


def test_audit_log_records_who_did_what_with_before_and_after():
    s = Store(clock=lambda: 1000.0)
    s.create(ab_flag(), "alice")
    s.update("checkout", {"enabled": False}, "bob", action="kill")
    log = s.audit("checkout")
    assert [(a["actor"], a["action"], a["version"]) for a in log] == [("bob", "kill", 2), ("alice", "create", 1)]
    assert log[0]["before"]["enabled"] is True and log[0]["after"]["enabled"] is False and log[1]["before"] is None and log[0]["at"] == 1000.0


def test_archive_disables_and_hides():
    s = Store()
    s.create(ab_flag(), "alice")
    s.create(ab_flag("other"), "alice")
    archived = s.archive("checkout", "bob")
    assert archived["archived"] and not archived["flag"]["enabled"]
    assert [f["flag"]["key"] for f in s.list()] == ["other"] and len(s.list(include_archived=True)) == 2
    assert list(s.ruleset()["flags"]) == ["other"]


def test_ruleset_version_changes_on_every_write_and_only_then():
    s = Store()
    v0 = s.ruleset_version()
    s.create(ab_flag(), "a")
    s.update("checkout", {"default_rollout": 5}, "a")
    assert s.ruleset_version() == v0 + 2
    s.get("checkout"), s.list(), s.ruleset(), s.record_exposures([("checkout", "u", "control")])
    assert s.ruleset_version() == v0 + 2
