"""hub.tmux.agents: Claude session mapping and recent-message tail."""
import json
import time

from hub.cache.event_store import EventStore
from hub.tmux.agents import last_messages, load_claude_sessions, session_counts


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def test_load_claude_sessions_maps_pane_and_ignores_non_json(tmp_path):
    _write(tmp_path / "a.json", {
        "sessionId": "sess-a", "name": "acme fix", "status": "busy",
        "tmux": "lab:@8.%34", "updatedAt": 10,
    })
    (tmp_path / "a.key").write_text(
        json.dumps({"sessionId": "secret", "tmux": "lab:@1.%99"}),
        encoding="utf-8")
    _write(tmp_path / "b.json", {"sessionId": "sess-b", "tmux": "@1.%7"})
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    _write(tmp_path / "no_tmux.json", {"sessionId": "sess-c"})
    _write(tmp_path / "bad_pane.json", {"sessionId": "sess-d", "tmux": "lab:@1.8"})
    _write(tmp_path / "list.json", ["not", "an", "object"])
    (tmp_path / "dir.json").mkdir()

    links = load_claude_sessions(tmp_path)
    assert set(links) == {"%34", "%7"}
    assert "%99" not in links
    link = links["%34"]
    assert link.provider == "claude" and link.session_id == "sess-a"
    assert link.name == "acme fix" and link.status == "busy"
    assert links["%7"].name == "" and links["%7"].status == ""


def test_load_claude_sessions_duplicate_pane_newest_updated_at_wins(tmp_path):
    _write(tmp_path / "old.json", {
        "sessionId": "old", "tmux": "lab:@1.%5", "updatedAt": 100})
    _write(tmp_path / "new.json", {
        "sessionId": "new", "tmux": "lab:@2.%5", "updatedAt": 200})
    _write(tmp_path / "mid.json", {
        "sessionId": "mid", "tmux": "lab:@3.%5", "updatedAt": 150})
    links = load_claude_sessions(tmp_path)
    assert links["%5"].session_id == "new"


def test_load_claude_sessions_missing_dir_is_empty(tmp_path):
    assert load_claude_sessions(tmp_path / "nope") == {}


def _store(tmp_path, events):
    db = tmp_path / "events.db"
    store = EventStore(db_path=db)
    try:
        for i, event in enumerate(events):
            store.store({
                "provider": "claude",
                "project": "widget-services",
                "event_type": "user",
                "timestamp": f"2026-01-01T00:00:0{i}Z",
                "session_id": event.get("session_id", "s1"),
                "summary": event.get("summary", ""),
                "full_text": event.get("full_text", ""),
            })
            time.sleep(0.002)
    finally:
        store.close()
    return db


def test_last_messages_orders_tail_and_caps_chars(tmp_path):
    db = _store(tmp_path, [
        {"summary": "sum one", "full_text": "full one"},
        {"summary": "sum two"},
        {"summary": "sum three", "full_text": "full three"},
        {"session_id": "other", "summary": "other session"},
    ])
    text = last_messages("s1", db)
    assert text == "full one\nsum two\nfull three"
    assert "other session" not in text

    capped = last_messages("s1", db, max_chars=12)
    assert len(capped) == 12
    assert capped == text[-12:]
    assert capped.endswith("three")


def test_last_messages_missing_db_and_broken_db(tmp_path):
    assert last_messages("s1", tmp_path / "absent.db") == ""
    broken = tmp_path / "broken.db"
    broken.write_text("not a sqlite database", encoding="utf-8")
    assert last_messages("s1", broken) == ""


def test_session_counts_counts_events_and_tool_events(tmp_path):
    db = tmp_path / "events.db"
    store = EventStore(db_path=db)
    try:
        for i, (sid, tool) in enumerate([
                ("s1", None), ("s1", ""), ("s1", "Bash"), ("s1", "Read"),
                ("other", "Bash")]):
            store.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "assistant",
                "timestamp": f"2026-01-01T00:00:0{i}Z",
                "session_id": sid, "summary": f"event {i}",
                "tool_name": tool,
            })
    finally:
        store.close()
    assert session_counts("s1", db) == (4, 2)
    assert session_counts("missing", db) == (0, 0)
    assert session_counts("s1", tmp_path / "absent.db") == (0, 0)


def test_session_counts_broken_db_is_zero(tmp_path):
    broken = tmp_path / "broken.db"
    broken.write_text("not a sqlite database", encoding="utf-8")
    assert session_counts("s1", broken) == (0, 0)
    assert session_counts("", tmp_path / "events.db") == (0, 0)
