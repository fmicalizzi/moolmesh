"""hub.tmux.agents: Claude session mapping and recent-message tail."""
import json
import time
from datetime import datetime, timezone

from hub.cache.event_store import EventStore
from hub.tmux.agents import (last_messages, load_claude_sessions,
                             map_other_agents, provider_of, session_counts,
                             session_last_event)
from hub.tmux.model import PaneRaw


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


NOW = 1_800_000_000.0


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _pane(pid="%1", command="opencode", procs=None, path="/work/acme"):
    return PaneRaw(host="devbox", session="lab", window_index=0,
                   window_name="w", window_id="@1", pane_id=pid,
                   pane_index=int(pid[1:]), pid=100, command=command,
                   path=path, title="", active=True, dead=False,
                   window_activity=0, width=80, height=24, content="",
                   procs=list(procs or []))


def _db(tmp_path, events):
    db = tmp_path / "events.db"
    store = EventStore(db_path=db)
    try:
        for i, event in enumerate(events):
            store.store({
                "provider": event.get("provider", "opencode"),
                "project": "widget-services",
                "event_type": "assistant",
                "timestamp": _iso(event["ts"]),
                "session_id": event["session_id"],
                "summary": event.get("summary", f"event {i}"),
                "full_text": event.get("full_text", ""),
                "cwd": event.get("cwd", "/work/acme"),
            })
    finally:
        store.close()
    return db


def test_provider_of_command_then_procs():
    assert provider_of("claude", []) == "claude"
    assert provider_of("opencode", []) == "opencode"
    assert provider_of("codex", []) == "codex"
    assert provider_of("qwen", []) == "qwen"
    assert provider_of("pi", []) == "pi"
    assert provider_of("gemini", []) == "gemini"
    assert provider_of("cursor-agent", []) == "cursor"
    assert provider_of("antigravity", []) == "antigravity"
    assert provider_of("bash", ["bash", "opencode"]) == "opencode"
    assert provider_of("bash", ["bash", "monitor.sh"]) is None
    assert provider_of("bash", ["bash", "cursor-agent"]) == "cursor"
    assert provider_of("claude", ["opencode"]) == "claude"
    assert provider_of("node", ["node", "opencode.js"]) == "opencode"


def test_exact_claude_registry_vs_probable_mapping(tmp_path):
    links = load_claude_sessions(tmp_path / "nowhere")
    assert links == {}
    _write(tmp_path / "a.json", {"sessionId": "claude-1", "tmux": "lab:@1.%1"})
    registry = load_claude_sessions(tmp_path)
    assert registry["%1"].confidence == "exacto"

    db = _db(tmp_path, [{"provider": "opencode", "session_id": "oc-1",
                         "ts": NOW - 60},
                        {"provider": "claude", "session_id": "claude-old",
                         "ts": NOW - 30}])
    mapped = map_other_agents(
        [_pane("%2", command="opencode"), _pane("%3", command="claude")],
        db, NOW, {"%2": NOW - 60, "%3": NOW - 30})
    assert mapped["%2"].provider == "opencode"
    assert mapped["%2"].session_id == "oc-1"
    assert mapped["%2"].confidence == "probable"
    assert mapped["%3"].provider == "claude"
    assert mapped["%3"].session_id == "claude-old"
    assert mapped["%3"].confidence == "probable"


def test_map_other_agents_cwd_match_recent_and_last_event(tmp_path):
    repo = tmp_path / "acme"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "sub"
    sub.mkdir()
    db = _db(tmp_path, [
        {"session_id": "old", "ts": NOW - 400_000, "cwd": str(repo)},
        {"session_id": "older", "ts": NOW - 500, "cwd": str(repo)},
        {"session_id": "latest", "ts": NOW - 80, "cwd": str(repo)},
    ])
    links = map_other_agents(
        [_pane("%1", command="opencode", path=str(sub))],
        db, NOW, {"%1": NOW - 80})
    assert links["%1"].session_id == "latest"
    assert links["%1"].last_event_at == NOW - 80

    links = map_other_agents(
        [_pane("%1", command="opencode", path=str(tmp_path / "other"))],
        db, NOW)
    assert links == {}


def test_map_other_agents_matches_only_within_the_same_git_root(tmp_path):
    repo = tmp_path / "acme"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "sub"
    sub.mkdir()
    other = tmp_path / "globex"
    (other / ".git").mkdir(parents=True)
    db = _db(tmp_path, [{"session_id": "repo-sess", "ts": NOW - 60,
                         "cwd": str(repo)}])
    assert map_other_agents(
        [_pane("%1", command="opencode", path=str(sub))], db, NOW
    )["%1"].session_id == "repo-sess"
    assert map_other_agents(
        [_pane("%1", command="opencode", path=str(other))], db, NOW) == {}



def test_map_other_agents_without_git_matches_only_equal(tmp_path):
    db = _db(tmp_path, [{"session_id": "exact", "ts": NOW - 60,
                         "cwd": "/work/acme"}])
    assert map_other_agents(
        [_pane("%1", command="opencode", path="/work/acme")], db, NOW
    )["%1"].session_id == "exact"
    assert map_other_agents(
        [_pane("%1", command="opencode", path="/work/acme/sub")], db, NOW) == {}


def test_map_other_agents_window_is_seven_days(tmp_path):
    old_dir = tmp_path / "stale"
    old_dir.mkdir()
    db = _db(old_dir, [{"session_id": "stale", "ts": NOW - 7 * 86400 - 1}])
    assert map_other_agents([_pane("%1", command="opencode")], db, NOW) == {}

    recent_dir = tmp_path / "recent"
    recent_dir.mkdir()
    db2 = _db(recent_dir, [{"session_id": "recent",
                            "ts": NOW - 3 * 86400}])
    links = map_other_agents([_pane("%1", command="opencode")], db2, NOW)
    assert links["%1"].session_id == "recent"


def test_two_panes_same_folder_disambiguated_by_time(tmp_path):
    db = _db(tmp_path, [
        {"session_id": "sess-a", "ts": NOW - 502},
        {"session_id": "sess-b", "ts": NOW - 98},
    ])
    panes = [_pane("%1", path="/work/acme"), _pane("%2", path="/work/acme")]
    links = map_other_agents(panes, db, NOW,
                             {"%1": NOW - 500, "%2": NOW - 100})
    assert links["%1"].session_id == "sess-a"
    assert links["%2"].session_id == "sess-b"
    assert links["%1"].last_event_at == NOW - 502
    assert links["%2"].last_event_at == NOW - 98


def test_two_panes_tie_is_not_mapped(tmp_path):
    db = _db(tmp_path, [{"session_id": "sess-a", "ts": NOW - 100}])
    panes = [_pane("%1", path="/work/acme"), _pane("%2", path="/work/acme")]
    links = map_other_agents(panes, db, NOW,
                             {"%1": NOW - 100, "%2": NOW - 100})
    assert links == {}


def test_timing_correlation_beyond_120s_does_not_map(tmp_path):
    db = _db(tmp_path, [{"session_id": "sess-a", "ts": NOW - 500},
                        {"session_id": "sess-b", "ts": NOW - 400}])
    panes = [_pane("%1", path="/work/acme"), _pane("%2", path="/work/acme")]
    links = map_other_agents(panes, db, NOW,
                             {"%1": NOW - 100, "%2": NOW - 200})
    assert links == {}


def test_session_last_event_and_opencode_last_messages(tmp_path):
    db = _db(tmp_path, [
        {"provider": "opencode", "session_id": "oc-1", "ts": NOW - 90,
         "summary": "first", "full_text": "full oc one"},
        {"provider": "opencode", "session_id": "oc-1", "ts": NOW - 30,
         "summary": "second"},
        {"provider": "claude", "session_id": "other", "ts": NOW - 10},
    ])
    assert session_last_event("oc-1", db) == NOW - 30
    assert session_last_event("missing", db) is None
    assert session_last_event("oc-1", tmp_path / "absent.db") is None
    text = last_messages("oc-1", db)
    assert text == "full oc one\nsecond"
    assert last_messages("other", db) == "event 2"
