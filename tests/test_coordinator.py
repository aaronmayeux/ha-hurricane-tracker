"""Tests for the coordinator's blocking pipeline and the storm summaries.

coordinator.py imports homeassistant at module level, so the few names it needs
are stubbed here; the functions under test are plain Python.
"""
import sys
import types

import pytest


def _stub(name, **attrs):
    mod = sys.modules.setdefault(name, types.ModuleType(name))
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


class _Base:
    def __init__(self, *a, **k):
        pass


_stub("homeassistant")
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_ir = _stub("homeassistant.helpers.issue_registry")
_stub("homeassistant.helpers", issue_registry=_ir)
_stub("homeassistant.helpers.storage", Store=_Base)
_stub("homeassistant.helpers.update_coordinator",
      DataUpdateCoordinator=_Base, UpdateFailed=Exception)
_stub("homeassistant.util")
_stub("homeassistant.util.unit_system", METRIC_SYSTEM=object())

from hurricane_tracker import coordinator, geometry  # noqa: E402

STORM = {"id": "gdacs-1", "latitudeNumeric": -15.0, "longitudeNumeric": 60.0,
         "name": "YANI", "_gdacs": {"episodeid": 1}}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(coordinator, "LIST_RETRY_DELAY_S", 0)


def _boom():
    raise OSError("timed out")


def test_list_source_retries_once():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("reset")
        return [STORM]

    errors = []
    assert coordinator._list_source("GDACS", flaky, {}, 1000, errors) == [STORM]
    assert len(calls) == 2 and errors == []


def test_list_source_serves_last_good_and_still_reports_the_error():
    lists = {"GDACS": {"storms": [STORM], "ts": 1000}}
    errors = []
    assert coordinator._list_source("GDACS", _boom, lists, 2000, errors) == [STORM]
    assert errors == ["GDACS"]


def test_list_source_drops_an_expired_list():
    lists = {"GDACS": {"storms": [STORM], "ts": 0}}
    now = coordinator.CACHE_MAX_AGE_MS + 1
    assert coordinator._list_source("GDACS", _boom, lists, now, []) == []


def _patch_feeds(monkeypatch, gdacs_list):
    monkeypatch.setattr(coordinator, "_nhc_list", lambda: [])
    monkeypatch.setattr(coordinator.gdacs, "list_storms", gdacs_list)
    monkeypatch.setattr(coordinator.gdacs, "fetch_storm_geometry", lambda s: {"x": 1})
    monkeypatch.setattr(coordinator, "assemble_payload",
                        lambda s, *a: {"stormId": s["id"], "meta": {"name": s["name"]}})


def test_storm_survives_a_failed_list_fetch(monkeypatch):
    cache, lists = {}, {}
    args = (30.0, -91.0, "global", "mi", "all", None, cache, lists)
    _patch_feeds(monkeypatch, lambda: [dict(STORM)])
    assert coordinator._build(*args)["count"] == 1
    monkeypatch.setattr(coordinator.gdacs, "list_storms", _boom)
    out = coordinator._build(*args)
    assert out["ok"] is True and out["storms"][0]["stormId"] == "gdacs-1"


def test_old_empty_list_never_reads_as_all_clear(monkeypatch):
    lists = {}
    args = (30.0, -91.0, "global", "mi", "all", None, {}, lists)
    _patch_feeds(monkeypatch, lambda: [])
    assert coordinator._build(*args)["reason"] == "clear"
    monkeypatch.setattr(coordinator.gdacs, "list_storms", _boom)
    assert coordinator._build(*args)["reason"] == "unavailable"


def test_storm_summaries_lists_every_storm_without_geometry():
    storms = [
        {"geo": {"land": [1]}, "meta": {"name": "YANI", "cat": "2", "wind": 98,
                                        "windUnit": "mph", "basinName": "South Pacific"}},
        {"stale": True, "meta": {"name": "BERTRAND", "cat": "4"}},
    ]
    out = geometry.storm_summaries(storms)
    assert [s["name"] for s in out] == ["YANI", "BERTRAND"]
    assert out[0]["category"] == "2" and out[0]["basin"] == "South Pacific"
    assert [s["stale"] for s in out] == [False, True]
    assert all("geo" not in s for s in out)
