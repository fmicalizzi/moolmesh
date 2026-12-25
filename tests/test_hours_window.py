"""The "last N hours" window compares UTC instants, not timestamp text (#2).

Stored timestamps arrive as ``...T...Z``, ``...+00:00`` and the naive space
form. A text comparison against ``datetime('now', '-N hours')`` (space form)
treats ``'T' > ' '``, so a ``T`` timestamp from earlier the same UTC day leaks
into the window. These tests put an event/session at 00:00:01 UTC and a cutoff
at 00:05 UTC of the same day: the real window excludes it; the old comparison
includes the ``T`` forms.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from hub.cache.event_store import EventStore


def _cutoff_case():
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = today + timedelta(minutes=5)
    if cutoff >= now - timedelta(seconds=2):
        pytest.skip("too close to UTC midnight for the fixed 00:05 cutoff")
    hours = (now - cutoff).total_seconds() / 3600.0
    old = today + timedelta(seconds=1)
    recent = now - timedelta(minutes=1)
    return hours, old, recent


def _fmt(dt: datetime, fmt: str) -> str:
    if fmt == "space":
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    if fmt == "Z":
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")


FORMATS = ("space", "Z", "offset")


@pytest.mark.parametrize("fmt", FORMATS)
def test_active_sessions_hours_window_uses_real_instants(tmp_path, fmt):
    from hub.mcp_server import _get_active_sessions

    hours, old, recent = _cutoff_case()
    db = tmp_path / "events.db"
    store = EventStore(db)
    store.store({
        "provider": "claude", "project": "acme/widget", "event_type": "user",
        "timestamp": _fmt(old, fmt), "summary": "old", "session_id": "s-old",
    })
    store.store({
        "provider": "claude", "project": "acme/widget", "event_type": "user",
        "timestamp": _fmt(recent, fmt), "summary": "recent",
        "session_id": "s-recent",
    })
    store.close()

    sessions = _get_active_sessions(str(db), hours=hours)
    assert [s["session_id"] for s in sessions] == ["s-recent"]


@pytest.mark.parametrize("fmt", FORMATS)
def test_get_sessions_hours_window_uses_real_instants(tmp_path, fmt):
    from hub.mcp_server import _get_sessions

    hours, old, recent = _cutoff_case()
    db = tmp_path / "events.db"
    store = EventStore(db)
    store.upsert_session(
        {"id": "s-old", "provider": "claude", "project": "acme/widget"},
        _fmt(old, fmt),
    )
    store.upsert_session(
        {"id": "s-recent", "provider": "claude", "project": "acme/widget"},
        _fmt(recent, fmt),
    )
    store.close()

    sessions = _get_sessions(str(db), hours=hours)
    assert [s["id"] for s in sessions] == ["s-recent"]


@pytest.mark.parametrize("fmt", FORMATS)
def test_event_store_get_sessions_hours_window_uses_real_instants(tmp_path, fmt):
    hours, old, recent = _cutoff_case()
    db = tmp_path / "events.db"
    store = EventStore(db)
    store.upsert_session(
        {"id": "s-old", "provider": "claude", "project": "acme/widget"},
        _fmt(old, fmt),
    )
    store.upsert_session(
        {"id": "s-recent", "provider": "claude", "project": "acme/widget"},
        _fmt(recent, fmt),
    )

    sessions = store.get_sessions(hours=hours)
    store.close()
    assert [s["id"] for s in sessions] == ["s-recent"]


def test_zero_hours_is_an_empty_window_everywhere(tmp_path):
    from hub.mcp_server import _get_active_sessions, _get_sessions

    hours, old, recent = _cutoff_case()
    db = tmp_path / "events.db"
    store = EventStore(db)
    for sid, ts in (("s-old", old), ("s-recent", recent)):
        store.store({
            "provider": "claude", "project": "acme/widget", "event_type": "user",
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "summary": sid,
            "session_id": sid,
        })
        store.upsert_session({"id": sid, "provider": "claude", "project": "acme/widget"},
                             ts.strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert _get_active_sessions(str(db), hours=0) == []
    assert _get_sessions(str(db), hours=0) == []
    assert store.get_sessions(hours=0) == []
    store.close()


def test_hours_cutoff_helper_parses_all_stored_formats():
    from hub import localtime

    now = datetime(2026, 12, 25, 16, 30, tzinfo=timezone.utc)
    cutoff = localtime.hours_cutoff(4, now)
    assert cutoff == datetime(2026, 12, 25, 12, 30, tzinfo=timezone.utc)
    for text in (
        "2026-12-25T12:29:59Z",
        "2026-12-25T12:29:59+00:00",
        "2026-12-25 12:29:59",
    ):
        assert localtime.within_hours(text, 4, now) is False
    for text in (
        "2026-12-25T12:30:00Z",
        "2026-12-25T12:30:00+00:00",
        "2026-12-25 12:30:00",
    ):
        assert localtime.within_hours(text, 4, now) is True
