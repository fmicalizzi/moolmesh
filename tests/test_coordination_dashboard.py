"""The read-only /coordination screen, its JSON API, masking and filters."""
from __future__ import annotations

import http.client
import http.server
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig

STATIC = Path(__file__).resolve().parent.parent / "hub" / "dashboard" / "static"
PAGE = STATIC / "coordination.html"
EXISTING_PAGES = ("dashboard.html", "analytics.html", "projects.html",
                  "timeline.html", "portfolio.html", "tmux.html")
NODE = shutil.which("node")

TODAY = date.today()


def _iso(days_ago: int, hour: int = 12) -> str:
    day = TODAY - timedelta(days=days_ago)
    return f"{day.isoformat()}T{hour:02d}:00:00Z"


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget",
              kind="code"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      kind=kind, github_enabled=True)


def _issue(number, *, title=None, state="open", author="alice",
           labels=(), assignees=(), milestone=None, created=None,
           updated=None, closed=None, is_pr=0, pr_state=None, pr_merged=None):
    created = created or _iso(20)
    return {
        "number": number, "title": title or f"Item {number}",
        "state": state, "author": author,
        "assignees": json.dumps(list(assignees)),
        "labels": json.dumps(list(labels)), "milestone_number": milestone,
        "created_at": created, "updated_at": updated or _iso(1),
        "closed_at": closed, "is_pull_request": is_pr,
        "pr_state": pr_state, "pr_merged_at": pr_merged,
    }


@pytest.fixture
def utc_system(monkeypatch):
    prior = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    if prior is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = prior
    time.tzset()


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    import hub.config as config_mod
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", path)

    def _set(text: str | None) -> None:
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
    return _set


@pytest.fixture
def coord_db(tmp_path, utc_system):
    db = tmp_path / "github.db"
    store = GitStore(db_path=db)
    rid = store.register_repo(_repo_cfg())
    store.set_github_identity(rid, 1001, "acme", "widget")
    store.mark_github_sync(rid)
    rid_g = store.register_repo(_repo_cfg(
        path="/Users/u/work/globex/libs", owner="globex", repo="libs"))
    store.set_github_identity(rid_g, 1002, "globex", "libs")
    store.mark_github_sync(rid_g)

    store.upsert_milestones(rid, [{
        "number": 7, "title": "M7", "state": "open",
        "due_on": (TODAY - timedelta(days=2)).isoformat(),
        "updated_at": _iso(1),
    }])
    store.upsert_issues(rid, [
        _issue(1, title="Closed in period", state="closed", labels=["bug"],
               created=_iso(20), updated=_iso(1), closed=_iso(1)),
        _issue(2, title="Updated in period", state="open", author="carol",
               labels=["api"], assignees=["bob"], created=_iso(20),
               updated=_iso(1)),
        _issue(3, title="Milestone overdue", state="open", milestone=7,
               created=_iso(5), updated=_iso(1)),
        _issue(10, title="Merged PR", state="closed", is_pr=1,
               pr_state="merged", created=_iso(10), updated=_iso(1),
               closed=_iso(1), pr_merged=_iso(1)),
        _issue(20, title="Epic parent", state="open", created=_iso(1),
               updated=_iso(1)),
        _issue(21, title="Closed child", state="closed", created=_iso(6),
               updated=_iso(5), closed=_iso(5)),
        _issue(22, title="Open child", state="open", created=_iso(5),
               updated=_iso(1)),
    ])
    store.upsert_issues(rid_g, [
        _issue(5, title="Globex item", state="closed", created=_iso(20),
               updated=_iso(1), closed=_iso(1)),
    ])
    store.upsert_projects(rid, [
        {"id": "P1", "owner": "acme", "number": 4,
         "title": "Acme Roadmap"},
        {"id": "P2", "owner": "acme", "number": 5,
         "title": "Acme Backlog"},
    ])
    store.upsert_project_items(rid, [
        {"item_id": "item-1", "project_id": "P1",
         "project_title": "Acme Roadmap", "content_type": "Issue",
         "content_number": 1, "title": "Closed in period", "status": "Done",
         "fields": [
             {"name": "Status", "type": "single_select", "value": "Done"},
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=1)).isoformat(),
              "date": (TODAY - timedelta(days=1)).isoformat()},
         ]},
        {"item_id": "item-2", "project_id": "P1",
         "project_title": "Acme Roadmap", "content_type": "Issue",
         "content_number": 2, "title": "Updated in period",
         "status": "In Progress", "fields": [
             {"name": "Status", "type": "single_select",
              "value": "In Progress"},
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=2)).isoformat(),
              "date": (TODAY - timedelta(days=2)).isoformat()},
             {"name": "Estimate", "type": "number", "value": 3.5},
             {"name": "Notes", "type": "text", "value": "hello"},
             {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
              "iteration_id": "it1", "start_date": "2026-11-16",
              "duration": 14},
         ]},
        {"item_id": "item-10", "project_id": "P1",
         "project_title": "Acme Roadmap", "content_type": "PullRequest",
         "content_number": 10, "title": "Merged PR",
         "status": "In Progress", "fields": [
             {"name": "Status", "type": "single_select",
              "value": "In Progress"},
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=2)).isoformat(),
              "date": (TODAY - timedelta(days=2)).isoformat()},
         ]},
        {"item_id": "item-21", "project_id": "P1",
         "project_title": "Acme Roadmap", "content_type": "Issue",
         "content_number": 21, "title": "Closed child", "status": "Done",
         "fields": [
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=4)).isoformat(),
              "date": (TODAY - timedelta(days=4)).isoformat()},
         ]},
        {"item_id": "item-22", "project_id": "P1",
         "project_title": "Acme Roadmap", "content_type": "Issue",
         "content_number": 22, "title": "Open child", "status": "Todo",
         "fields": [
             {"name": "Start date", "type": "date",
              "value": (TODAY - timedelta(days=10)).isoformat(),
              "date": (TODAY - timedelta(days=10)).isoformat()},
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=3)).isoformat(),
              "date": (TODAY - timedelta(days=3)).isoformat()},
         ]},
        {"item_id": "item-3", "project_id": "P2",
         "project_title": "Acme Backlog", "content_type": "Issue",
         "content_number": 3, "title": "Milestone overdue",
         "status": "Todo", "fields": [
             {"name": "Start date", "type": "date",
              "value": (TODAY - timedelta(days=12)).isoformat(),
              "date": (TODAY - timedelta(days=12)).isoformat()},
         ]},
    ])
    store.upsert_projects(rid_g, [
        {"id": "P3", "owner": "globex", "number": 9,
         "title": "Globex Ops"},
    ])
    store.upsert_project_items(rid_g, [
        {"item_id": "item-g5", "project_id": "P3",
         "project_title": "Globex Ops", "content_type": "Issue",
         "content_number": 5, "title": "Globex item", "status": "Done",
         "fields": [
             {"name": "Due", "type": "date",
              "value": (TODAY - timedelta(days=5)).isoformat(),
              "date": (TODAY - timedelta(days=5)).isoformat()},
         ]},
    ])
    store.replace_references(rid, 10, "body", "", [
        {"ref_type": "closing", "target_repo": "acme/widget",
         "target_number": 1},
        {"ref_type": "external", "target_code": "TKT-9"},
    ])
    store.replace_references(rid, 2, "title", "", [
        {"ref_type": "issue", "target_repo": "acme/widget",
         "target_number": 20},
        {"ref_type": "cross_repo", "target_repo": "globex/libs",
         "target_number": 5},
    ])
    store.replace_references(rid, 20, "api", "", [
        {"ref_type": "sub_issue", "target_repo": "acme/widget",
         "target_number": 21},
        {"ref_type": "sub_issue", "target_repo": "acme/widget",
         "target_number": 22},
    ])
    store.upsert_issue_events(rid, 1, [
        {"event_id": "e1", "event_type": "closed", "field": "",
         "old_value": "open", "new_value": "closed", "actor": "alice",
         "occurred_at": _iso(1)},
        {"event_id": "e2", "event_type": "status_changed", "field": "Status",
         "old_value": "Todo", "new_value": "Done", "actor": "bob",
         "occurred_at": _iso(10)},
    ])
    store.upsert_issue_events(rid, 2, [
        {"event_id": "e3", "event_type": "status_changed", "field": "Status",
         "old_value": "Todo", "new_value": "In Progress", "actor": "carol",
         "occurred_at": _iso(0)},
    ])
    store.close()
    return str(db)


def _filters(**overrides):
    base = {"repo": None, "owner": None, "board": None, "days": 30}
    base.update(overrides)
    return base


def _get(port, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _start_stub(monkeypatch, coord_db, allowed_hosts=("dash.example",)):
    from hub.dashboard.server import DashboardServer
    monkeypatch.setattr("hub.mcp_server.GITHUB_DB", coord_db)
    stub = SimpleNamespace(
        host="127.0.0.1",
        config=HubConfig(dashboard_allowed_hosts=list(allowed_hosts)))
    handler = DashboardServer._make_handler(stub)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port, thread


def _stop(httpd, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


# ── static page and navigation ──────────────────────────────────────────────

def test_coordination_page_exists_self_contained_and_no_innerhtml():
    assert PAGE.is_file()
    raw = PAGE.read_text(encoding="utf-8")
    code = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    assert "http://" not in code and "https://" not in code
    assert "<script src" not in code.lower()
    assert "<link" not in code.lower()
    assert "<style>" in raw and "<script>" in raw
    assert "function escapeHtml(" in raw
    assert "escapeHtml(" in raw[raw.index("function escapeHtml(") + 20:]
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                 "document.write", "eval("):
        assert sink not in raw
    for needle in ("/api/coordination/overview", "Vencidos", "Tableros",
                   "Épicas", "Historial de estados", "Referencias",
                   "Sin datos de coordinación", "repo u owner"):
        assert needle in raw, needle


def test_coordination_page_uses_escape_helper_for_all_five_chars():
    raw = PAGE.read_text(encoding="utf-8")
    start = raw.index("function escapeHtml(")
    end = raw.index("\n  }", start) + 4
    helper = raw[start:end]
    for entity in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert entity in helper
    assert "textContent" not in helper


@pytest.mark.skipif(not NODE, reason="node is not available")
def test_coordination_script_passes_node_check(tmp_path):
    raw = PAGE.read_text(encoding="utf-8")
    start = raw.index("<script>") + len("<script>")
    end = raw.index("</script>", start)
    script = tmp_path / "coordination.js"
    script.write_text(raw[start:end], encoding="utf-8")
    result = subprocess.run([NODE, "--check", str(script)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_existing_pages_link_to_coordination():
    for name in EXISTING_PAGES:
        page = (STATIC / name).read_text(encoding="utf-8")
        assert 'href="/coordination"' in page, name
        assert ">Coordinación</a>" in page, name
    raw = PAGE.read_text(encoding="utf-8")
    assert 'href="/coordination" class="active"' in raw


# ── routes and Host ─────────────────────────────────────────────────────────

def test_coordination_routes_and_host_check(monkeypatch, coord_db,
                                            config_file):
    config_file(None)
    httpd, port, thread = _start_stub(monkeypatch, coord_db)
    try:
        status, headers, body = _get(port, "/coordination")
        assert status == 200
        assert "text/html" in headers["content-type"]
        assert b"<!DOCTYPE html>" in body
        assert b"/api/coordination/overview" in body
        status, headers, body = _get(port, "/coordination?days=7#section-epics")
        assert status == 200 and b"<!DOCTYPE html>" in body

        status, headers, body = _get(port, "/api/coordination/overview")
        assert status == 200
        assert "application/json" in headers["content-type"]
        data = json.loads(body)
        assert data["summary"]["boards"] == 3
        assert data["boards"] and data["references"] and data["epics"]

        status, _headers, body = _get(port, "/api/coordination?days=7")
        assert status == 200 and json.loads(body)["filters"]["days"] == 7

        status, _headers, body = _get(port, "/api/coordination/boards")
        assert status == 200
        board_data = json.loads(body)
        assert "boards" in board_data and "history" not in board_data

        status, _headers, body = _get(port, "/api/coordination/unknown")
        assert status == 404

        for path in ("/coordination", "/api/coordination/overview",
                     "/api/coordination/boards"):
            status, headers, body = _get(
                port, path, headers={"Host": "evil.example"})
            assert status == 421, path
            assert json.loads(body)["ok"] is False
            assert "access-control-allow-origin" not in headers

        for host in ("localhost:5200", "127.0.0.1:5200", "dash.example"):
            status, _h, _b = _get(port, "/api/coordination/overview",
                                  headers={"Host": host})
            assert status == 200, host
    finally:
        _stop(httpd, thread)


def test_coordination_route_400_on_bad_params(monkeypatch, coord_db,
                                              config_file):
    config_file(None)
    httpd, port, thread = _start_stub(monkeypatch, coord_db)
    try:
        for query, param in (
            ("nope=1", "nope"),
            ("repo=acme", "repo"),
            ("repo=acme/widget&owner=acme", "owner"),
            ("days=0", "days"),
            ("days=abc", "days"),
            ("days=366", "days"),
            ("days=7&days=30", "days"),
            ("board=", "board"),
        ):
            status, _headers, body = _get(
                port, "/api/coordination/overview?" + query)
            assert status == 400, query
            data = json.loads(body)
            assert "error" in data and data["param"] == param, query
            assert isinstance(data["accepted"], list)
    finally:
        _stop(httpd, thread)


# ── data, filters, overdue, epics ───────────────────────────────────────────

def test_overview_sections(coord_db, config_file):
    from hub.dashboard.coordination import build_coordination
    config_file(None)
    data = build_coordination(coord_db, _filters(), today=TODAY, hide=False,
                              per_contributor=True)
    assert data["reason"] is None
    assert data["summary"]["boards"] == 3
    assert data["summary"]["cards"] == 7
    assert data["summary"]["overdue"] == 3
    assert data["filters"]["days"] == 30
    assert data["filters"]["since"] == (TODAY - timedelta(days=29)).isoformat()
    assert data["filters"]["until"] == TODAY.isoformat()

    board_titles = {b["title"] for b in data["boards"]}
    assert board_titles == {"Acme Roadmap", "Acme Backlog", "Globex Ops"}
    roadmap = next(b for b in data["boards"] if b["title"] == "Acme Roadmap")
    card = next(c for c in roadmap["cards"] if c["content_number"] == 2)
    fields = {f["name"]: f for f in card["fields"]}
    assert fields["Estimate"]["number"] == 3.5
    assert fields["Notes"]["value"] == "hello"
    assert fields["Sprint"]["detail"]["start_date"] == "2026-11-16"
    assert fields["Due"]["date"] == (TODAY - timedelta(days=2)).isoformat()

    overdue = data["overdue"]
    assert {(o["kind"], o["number"], o["field"]) for o in overdue} == {
        ("card", 2, "Due"), ("card", 22, "Due"),
        ("issue", 3, "milestone"),
    }
    assert all(o["due"] < TODAY.isoformat() for o in overdue)
    assert ("card", 3, "Start date") not in {
        (o["kind"], o["number"], o["field"]) for o in overdue}
    child_overdue = next(o for o in overdue if o["number"] == 22)
    assert child_overdue["field"] == "Due"
    assert child_overdue["due"] == (TODAY - timedelta(days=3)).isoformat()
    card_overdue = next(o for o in overdue if o["number"] == 2)
    assert card_overdue["project"] == "Acme Roadmap"
    assert card_overdue["repo"] == "acme/widget"
    issue_overdue = next(o for o in overdue if o["kind"] == "issue")
    assert issue_overdue["number"] == 3

    epics = data["epics"]
    assert len(epics) == 1
    epic = epics[0]
    assert epic["parent_number"] == 20
    assert epic["parent_title"] == "Epic parent"
    assert epic["total"] == 2 and epic["closed"] == 1 and epic["open"] == 1
    assert epics[0]["progress"] == 0.5
    children = {c["number"]: c for c in epic["children"]}
    assert children[21]["closed"] is True
    assert children[22]["closed"] is False
    assert children[21]["title"] == "Closed child"

    refs = data["references"]
    assert data["summary"]["references"] == 6
    by_type = {}
    for ref in refs:
        by_type.setdefault(ref["ref_type"], []).append(ref)
    assert by_type["closing"][0]["relation"] == "pr_to_issue"
    assert by_type["issue"][0]["relation"] == "issue_to_issue"
    assert by_type["external"][0]["target_code"] == "TKT-9"

    history = data["history"]
    assert [e["event_id"] for e in history] == ["e3", "e1", "e2"]
    assert history[0]["actor"] == "carol"
    assert history[1]["actor"] == "alice"
    assert history[2]["title"] == "Closed in period"
    assert history[0]["occurred_at"].endswith("Z")
    assert data["activity"]["schema"] == "activity.v1"
    assert data["activity"]["repos"]


def test_history_is_the_newest_events_across_repos(tmp_path, utc_system,
                                                   config_file):
    from hub.dashboard.coordination import build_coordination
    config_file(None)
    db = tmp_path / "github.db"
    store = GitStore(db_path=db)
    rid_new = store.register_repo(_repo_cfg())
    store.set_github_identity(rid_new, 1001, "acme", "widget")
    rid_old = store.register_repo(_repo_cfg(
        path="/Users/u/work/globex/libs", owner="globex", repo="libs"))
    store.set_github_identity(rid_old, 1002, "globex", "libs")
    old_events = []
    for i in range(600):
        old_events.append({
            "event_id": f"old-{i}", "event_type": "closed", "field": "",
            "old_value": "open", "new_value": "closed", "actor": "alice",
            "occurred_at": _iso(2 + (i % 19), i % 24),
        })
    store.upsert_issue_events(rid_old, 1, old_events)
    store.upsert_issue_events(rid_new, 1, [{
        "event_id": "newest", "event_type": "closed", "field": "",
        "old_value": "open", "new_value": "closed", "actor": "bob",
        "occurred_at": _iso(1, 23),
    }])
    store.close()
    data = build_coordination(str(db), _filters(), today=TODAY, hide=False,
                              per_contributor=True)
    assert data["summary"]["history_total"] == 601
    assert len(data["history"]) == 200
    assert data["history"][0]["event_id"] == "newest"
    assert data["history"][0]["repo"] == "acme/widget"


def test_filters_repo_owner_board_and_days(coord_db, config_file):
    from hub.dashboard.coordination import build_coordination
    config_file(None)
    by_repo = build_coordination(
        coord_db, _filters(repo="ACME/Widget"), today=TODAY, hide=False,
        per_contributor=True)
    assert {b["repo"] for b in by_repo["boards"]} == {"acme/widget"}
    assert {o["repo"] for o in by_repo["overdue"]} == {"acme/widget"}
    assert all(r["repo"] == "acme/widget" for r in by_repo["references"])
    assert all(r["label"] == "acme/widget"
               for r in [x["repo"] for x in by_repo["activity"]["repos"]])
    assert {e["repo"] for e in by_repo["history"]} == {"acme/widget"}

    by_owner = build_coordination(
        coord_db, _filters(owner="globex"), today=TODAY, hide=False,
        per_contributor=True)
    assert [b["title"] for b in by_owner["boards"]] == ["Globex Ops"]
    assert [r["repo"] for r in by_owner["history"]] == []
    assert all(r["repo"] == "globex/libs" for r in by_owner["references"])
    assert by_owner["overdue"] == []
    assert by_owner["epics"] == []
    assert [r["repo"]["label"] for r in by_owner["activity"]["repos"]] == [
        "globex/libs"]

    by_owner_acme = build_coordination(
        coord_db, _filters(owner="ACME"), today=TODAY, hide=False,
        per_contributor=True)
    assert {b["title"] for b in by_owner_acme["boards"]} == {
        "Acme Roadmap", "Acme Backlog"}
    assert all(r["repo"] != "globex/libs"
               for r in by_owner_acme["references"])

    by_board = build_coordination(
        coord_db, _filters(board="P2"), today=TODAY, hide=False,
        per_contributor=True)
    assert [b["project_id"] for b in by_board["boards"]] == ["P2"]
    assert {b["project_id"] for b in by_board["available_boards"]} == {
        "P1", "P2", "P3"}
    assert by_board["overdue"] == [
        o for o in by_board["overdue"] if o["kind"] == "issue"]

    one_day = build_coordination(
        coord_db, _filters(days=1), today=TODAY, hide=False,
        per_contributor=True)
    assert [e["event_id"] for e in one_day["history"]] == ["e3"]
    assert one_day["filters"]["since"] == TODAY.isoformat()
    week = build_coordination(
        coord_db, _filters(days=7), today=TODAY, hide=False,
        per_contributor=True)
    assert [e["event_id"] for e in week["history"]] == ["e3", "e1"]


# ── privacy masking ─────────────────────────────────────────────────────────

def test_hide_project_names_masks_every_surface(coord_db, config_file):
    from hub.dashboard.coordination import build_coordination, coordination_payload
    config_file("[workspace]\nhide_project_names = true\n")
    data = build_coordination(
        coord_db, _filters(owner="acme", board="P1"), today=TODAY,
        per_contributor=True)
    blob = json.dumps(data).lower()
    for name in ("acme", "globex", "widget", "libs", "roadmap", "backlog",
                 "ops"):
        assert name not in blob, name
    assert data["boards"][0]["repo"].startswith("hidden:")
    assert data["boards"][0]["title"].startswith("hidden:")
    assert data["boards"][0]["owner"].startswith("hidden:")
    assert data["filters"]["owner"].startswith("hidden:")
    assert data["available_boards"][0]["repo"].startswith("hidden:")
    assert all(r["repo"].startswith("hidden:") for r in data["references"])
    assert all(r["repo"].startswith("hidden:") for r in data["history"])
    assert all(r["label"].startswith("hidden:")
               for r in [x["repo"] for x in data["activity"]["repos"]])
    assert data["epics"][0]["repo"].startswith("hidden:")
    assert data["overdue"][0]["repo"].startswith("hidden:")
    assert data["overdue"][0]["project"].startswith("hidden:")

    status, unknown = coordination_payload(
        coord_db, "repo=acme/unknown", today=TODAY, hide=True,
        per_contributor=True)
    assert status == 200
    blob2 = json.dumps(unknown).lower()
    assert "acme" not in blob2 and "unknown" not in blob2
    assert "not registered" in blob2
    assert not unknown["boards"] and unknown["reason"]


def test_people_are_hidden_unless_per_contributor(coord_db, config_file):
    from hub.dashboard.coordination import build_coordination
    config_file(None)
    default = build_coordination(
        coord_db, _filters(), today=TODAY, hide=False)
    blob = json.dumps(default).lower()
    for person in ("alice", "bob", "carol"):
        assert person not in blob, person
    assert all(e["actor"] in ("", "persona") for e in default["history"])
    assert any(e["actor"] == "persona" for e in default["history"])
    assert default["filters"]["per_contributor"] is False
    elements = [el for repo in default["activity"]["repos"]
                for el in repo["elements"]]
    assert elements and all(el["author"] in ("", "persona") for el in elements)
    assert all(all(a == "persona" for a in el["assignees"])
               for el in elements)

    config_file("[team]\nper_contributor = true\n")
    enabled = build_coordination(
        coord_db, _filters(), today=TODAY, hide=False)
    assert enabled["filters"]["per_contributor"] is True
    actors = {e["actor"] for e in enabled["history"]}
    assert {"alice", "bob", "carol"} <= actors
    assert "persona" not in actors


def test_people_masked_even_with_other_filters(coord_db, config_file):
    from hub.dashboard.coordination import build_coordination
    config_file("[team]\nper_contributor = false\n")
    data = build_coordination(
        coord_db, _filters(owner="acme", days=1), today=TODAY, hide=False)
    blob = json.dumps(data).lower()
    for person in ("alice", "bob", "carol"):
        assert person not in blob, person


# ── empty / unmigrated database ─────────────────────────────────────────────

def test_missing_unmigrated_and_empty_databases(tmp_path, config_file):
    from hub.dashboard.coordination import coordination_payload
    config_file(None)
    missing = tmp_path / "nope.db"
    status, body = coordination_payload(str(missing), today=TODAY)
    assert status == 200
    assert body["reason"] and "not found" in body["reason"]
    assert body["boards"] == [] and body["overdue"] == []
    assert body["history"] == [] and body["references"] == []
    assert body["epics"] == []

    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.execute("CREATE TABLE repos (id INTEGER, owner TEXT, repo_name TEXT)")
    conn.commit()
    conn.close()
    status, body = coordination_payload(str(old), today=TODAY)
    assert status == 200
    assert "coordination tables" in body["reason"]
    assert body["boards"] == [] and body["history"] == []
    assert body["references"] == [] and body["epics"] == []

    empty = tmp_path / "empty.db"
    store = GitStore(empty)
    store.register_repo(_repo_cfg())
    store.close()
    status, body = coordination_payload(str(empty), today=TODAY)
    assert status == 200
    assert body["reason"]
    assert body["summary"]["boards"] == 0
    assert body["summary"]["cards"] == 0
    assert body["boards"] == [] and body["history"] == []


def test_empty_database_over_http(monkeypatch, tmp_path, config_file):
    config_file(None)
    httpd, port, thread = _start_stub(monkeypatch, str(tmp_path / "none.db"))
    try:
        status, _headers, raw = _get(port, "/api/coordination/overview")
        assert status == 200
        data = json.loads(raw)
        assert "not found" in data["reason"]
        assert data["boards"] == [] and data["summary"]["boards"] == 0
    finally:
        _stop(httpd, thread)


# ── parameter validation unit ───────────────────────────────────────────────

def test_parse_coordination_query():
    from hub.dashboard.coordination import parse_coordination_query
    f, err = parse_coordination_query("")
    assert err is None and f == {"repo": None, "owner": None, "board": None,
                                 "days": 30}
    f, err = parse_coordination_query(
        "repo=Acme/Widget&board=P1&days=7")
    assert err is None and f == {"repo": "Acme/Widget", "owner": None,
                                 "board": "P1", "days": 7}
    f, err = parse_coordination_query("owner=acme&days=365")
    assert err is None and f["owner"] == "acme" and f["days"] == 365
    for query in ("repo=", "repo=acme", "owner=", "owner=a/b",
                  "repo=acme/widget&owner=acme", "board=", "days=0",
                  "days=366", "days=x", "days=7&days=14", "other=1"):
        f, err = parse_coordination_query(query)
        assert f is None and err is not None, query
        assert {"error", "param", "accepted"} <= set(err)
