"""Read-only local MCP tools over the coordination data (E19/E20).

Synthetic acme fixtures, no network, isolated HOME/config via tests/conftest.py.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import timezone
from pathlib import Path

import pytest

from hub.activity import build_activity
from hub.cache.git_store import GitStore
from hub.config import RepoConfig


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget",
              kind="code"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      kind=kind, github_enabled=True)


def _issue(number, *, title=None, state="open", author="alice",
           labels=(), assignees=(), milestone=None,
           created="2026-11-02T12:00:00Z", updated=None, closed=None,
           is_pr=0, pr_state=None, pr_merged=None):
    return {
        "number": number, "title": title or f"Item {number}",
        "state": state, "author": author,
        "assignees": json.dumps(list(assignees)),
        "labels": json.dumps(list(labels)), "milestone_number": milestone,
        "created_at": created, "updated_at": updated or created,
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
    """A migrated github.db with a board, references, events and issues."""
    db = tmp_path / "github.db"
    store = GitStore(db_path=db)
    rid = store.register_repo(_repo_cfg())
    store.set_github_identity(rid, 1001, "acme", "widget")
    store.mark_github_sync(rid)
    store.upsert_issues(rid, [
        _issue(1, title="Closed in period", state="closed", author="alice",
               labels=["bug"], created="2026-10-20T12:00:00Z",
               updated="2026-11-02T12:00:00Z", closed="2026-11-02T12:00:00Z"),
        _issue(2, title="Updated in period", state="open", author="carol",
               labels=["api"], assignees=["bob"], created="2026-10-01T12:00:00Z",
               updated="2026-11-03T08:00:00Z"),
        _issue(10, title="Merged PR", state="closed", author="alice",
               labels=["feature"], is_pr=1, pr_state="merged",
               created="2026-11-01T12:00:00Z",
               updated="2026-11-02T17:00:00Z", closed="2026-11-02T17:00:00Z",
               pr_merged="2026-11-02T17:00:00Z"),
    ])
    store.upsert_pr_stats(rid, [{
        "number": 10, "additions": 120, "deletions": 30, "changed_files": 4,
        "updated_at": "2026-11-02T17:00:00Z",
        "closing_refs": [("acme/widget", 1)], "closing_refs_total": 1}])
    store.upsert_projects(rid, [
        {"id": "P1", "owner": "acme", "number": 4, "title": "Acme Roadmap"},
        {"id": "P2", "owner": "acme", "number": 5, "title": "Acme Backlog"},
    ])
    store.upsert_project_items(rid, [
        {"item_id": "item-1", "project_id": "P1", "project_title": "Acme Roadmap",
         "content_type": "Issue", "content_number": 1,
         "title": "Closed in period", "status": "Done", "fields": [
             {"name": "Status", "type": "single_select", "value": "Done"},
             {"name": "Due", "type": "date", "value": "2026-11-30",
              "date": "2026-11-30"},
             {"name": "Estimate", "type": "number", "value": 3.5},
             {"name": "Notes", "type": "text", "value": "hello"},
             {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
              "iteration_id": "it1", "start_date": "2026-11-16", "duration": 14},
         ]},
        {"item_id": "item-10", "project_id": "P1", "project_title": "Acme Roadmap",
         "content_type": "PullRequest", "content_number": 10,
         "title": "Merged PR", "status": "In Progress", "fields": [
             {"name": "Status", "type": "single_select", "value": "In Progress"}]},
        {"item_id": "item-2", "project_id": "P2", "project_title": "Acme Backlog",
         "content_type": "Issue", "content_number": 2,
         "title": "Updated in period", "status": "Todo", "fields": []},
    ])
    store.replace_references(rid, 1, "body", "", [
        {"ref_type": "closing", "target_repo": "acme/widget", "target_number": 1},
        {"ref_type": "external", "target_code": "TKT-9"},
        {"ref_type": "cross_repo", "target_repo": "globex/libs", "target_number": 7},
    ])
    store.replace_references(rid, 1, "title", "", [
        {"ref_type": "issue", "target_repo": "acme/widget", "target_number": 2},
    ])
    store.upsert_issue_events(rid, 1, [
        {"event_id": "e1", "event_type": "closed", "field": "",
         "old_value": "open", "new_value": "closed", "actor": "alice",
         "occurred_at": "2026-11-02T12:00:00Z"},
        {"event_id": "e2", "event_type": "status_changed", "field": "Status",
         "old_value": "Todo", "new_value": "Done", "actor": "bob",
         "occurred_at": "2026-11-03T09:00:00Z"},
    ])
    store.upsert_issue_events(rid, 2, [{
        "event_id": "e3", "event_type": "reopened", "field": "",
        "old_value": "closed", "new_value": "open", "actor": "carol",
        "occurred_at": "2026-11-01T08:00:00Z"}])
    store.close()
    return str(db)


# ── projects / fields ────────────────────────────────────────────────────────

class TestGithubProjects:
    def test_projects_cards_and_typed_fields(self, coord_db):
        from hub.mcp_server import _get_github_projects
        res = _get_github_projects(coord_db, hide=False)
        assert [p["project_id"] for p in res["projects"]] == ["P1", "P2"]
        assert res["projects"][0]["title"] == "Acme Roadmap"
        assert res["total"] == 3 and res["returned"] == 3
        assert res["has_more"] is False and res["next_offset"] is None
        cards = {(c["project_id"], c["item_id"]): c for c in res["cards"]}
        assert set(cards) == {("P1", "item-1"), ("P1", "item-10"),
                              ("P2", "item-2")}
        fields = {f["name"]: f for f in cards[("P1", "item-1")]["fields"]}
        assert fields["Status"] == {"name": "Status", "type": "single_select",
                                    "value": "Done"}
        assert fields["Due"]["date"] == "2026-11-30"
        assert fields["Estimate"]["number"] == 3.5
        assert fields["Sprint"]["detail"] == {
            "iteration_id": "it1", "start_date": "2026-11-16", "duration": 14}
        assert cards[("P1", "item-10")]["content_type"] == "PullRequest"

    def test_filters_and_pagination(self, coord_db):
        from hub.mcp_server import _get_github_projects
        by_repo = _get_github_projects(coord_db, repo="ACME/Widget", hide=False)
        assert by_repo["total"] == 3
        by_owner = _get_github_projects(coord_db, owner="acme", number=5,
                                        hide=False)
        assert [p["project_id"] for p in by_owner["projects"]] == ["P2"]
        assert [c["item_id"] for c in by_owner["cards"]] == ["item-2"]
        by_id = _get_github_projects(coord_db, project_id="P1", hide=False)
        assert by_id["total"] == 2
        page1 = _get_github_projects(coord_db, limit=2, offset=0, hide=False)
        page2 = _get_github_projects(coord_db, limit=2, offset=2, hide=False)
        assert page1["returned"] == 2 and page1["has_more"] is True
        assert page1["next_offset"] == 2
        assert page2["returned"] == 1 and page2["has_more"] is False
        assert (set(c["item_id"] for c in page1["cards"])
                | set(c["item_id"] for c in page2["cards"])) == {
            "item-1", "item-10", "item-2"}

    def test_hide_project_names_masks_visible_names(self, coord_db):
        from hub.mcp_server import _get_github_projects
        res = _get_github_projects(coord_db, hide=True)
        blob = json.dumps(res).lower()
        assert "acme" not in blob and "roadmap" not in blob
        assert res["projects"][0]["title"].startswith("hidden:")
        assert res["projects"][0]["repo"].startswith("hidden:")
        assert res["cards"][0]["project"].startswith("hidden:")

    def test_missing_db_unmigrated_and_no_data(self, tmp_path):
        from hub.mcp_server import _get_github_projects
        missing = _get_github_projects(str(tmp_path / "nope.db"))
        assert missing["cards"] == [] and missing["projects"] == []
        assert "not found" in missing["reason"]
        old = tmp_path / "old.db"
        c = sqlite3.connect(old)
        c.execute("CREATE TABLE repos (id INTEGER, owner TEXT, repo_name TEXT)")
        c.commit()
        c.close()
        res = _get_github_projects(str(old))
        assert res["projects"] == [] and res["cards"] == []
        assert "coordination tables" in res["reason"]
        empty_db = tmp_path / "empty.db"
        GitStore(empty_db).close()
        empty = _get_github_projects(str(empty_db))
        assert empty["projects"] == [] and "reason" in empty

    def test_exclusion_and_bad_repo(self, coord_db, config_file):
        from hub.mcp_server import _get_github_projects
        assert "reason" in _get_github_projects(coord_db, repo="badformat")
        assert "not registered" in _get_github_projects(
            coord_db, repo="globex/nope")["reason"]
        config_file('[workspace]\nexclude_repos = ["acme/widget"]\n')
        res = _get_github_projects(coord_db, repo="acme/widget")
        assert res["cards"] == [] and "not registered" in res["reason"]


# ── references ───────────────────────────────────────────────────────────────

class TestGithubReferences:
    def test_filters_and_pagination(self, coord_db):
        from hub.mcp_server import _get_github_references
        allrefs = _get_github_references(coord_db, hide=False)
        assert allrefs["total"] == 4 and allrefs["returned"] == 4
        assert {r["ref_type"] for r in allrefs["references"]} == {
            "closing", "external", "cross_repo", "issue"}
        by_src = _get_github_references(coord_db, repo="acme/widget", hide=False)
        assert by_src["total"] == 4
        by_dest = _get_github_references(coord_db, target_repo="GLOBEX/LIBS",
                                         hide=False)
        assert by_dest["total"] == 1
        assert by_dest["references"][0]["target_number"] == 7
        by_num = _get_github_references(coord_db, target_repo="acme/widget",
                                        target_number=2, hide=False)
        assert by_num["total"] == 1
        assert by_num["references"][0]["ref_type"] == "issue"
        by_code = _get_github_references(coord_db, target_code="tkt-9",
                                         hide=False)
        assert by_code["total"] == 1
        assert by_code["references"][0]["target_code"] == "TKT-9"
        type_f = _get_github_references(coord_db, ref_type="closing", hide=False)
        assert type_f["total"] == 1
        page = _get_github_references(coord_db, limit=2, offset=2, hide=False)
        assert page["total"] == 4 and page["returned"] == 2
        assert page["has_more"] is False
        beyond = _get_github_references(coord_db, offset=99, hide=False)
        assert beyond["references"] == [] and "offset" in beyond["reason"]

    def test_hide_and_missing(self, coord_db, tmp_path):
        from hub.mcp_server import _get_github_references
        res = _get_github_references(coord_db, hide=True)
        blob = json.dumps(res).lower()
        assert "acme" not in blob and "globex" not in blob
        assert all(r["repo"].startswith("hidden:") for r in res["references"])
        missing = _get_github_references(str(tmp_path / "nope.db"))
        assert missing["references"] == [] and "not found" in missing["reason"]
        old = tmp_path / "old.db"
        c = sqlite3.connect(old)
        c.execute("CREATE TABLE repos (id INTEGER, owner TEXT, repo_name TEXT)")
        c.commit()
        c.close()
        res2 = _get_github_references(str(old))
        assert res2["references"] == [] and "coordination tables" in res2["reason"]

    def test_target_repo_excluded(self, coord_db, config_file):
        from hub.mcp_server import _get_github_references
        config_file('[workspace]\nexclude_repos = ["globex/libs"]\n')
        res = _get_github_references(coord_db, hide=False)
        assert res["total"] == 3
        assert all(r["target_repo"] != "globex/libs" for r in res["references"])


# ── issue events ─────────────────────────────────────────────────────────────

class TestGithubIssueEvents:
    def test_by_issue_and_date_range(self, coord_db):
        from hub.mcp_server import _get_github_issue_events
        all_ev = _get_github_issue_events(coord_db, tz=timezone.utc, hide=False)
        assert all_ev["total"] == 3 and all_ev["returned"] == 3
        assert all_ev["timezone"] == "UTC"
        one = _get_github_issue_events(coord_db, repo="acme/widget",
                                      issue_number=1, tz=timezone.utc,
                                      hide=False)
        assert [e["event_id"] for e in one["events"]] == ["e1", "e2"]
        assert one["events"][0]["occurred_at"] == "2026-11-02T12:00:00Z"
        assert one["events"][0]["actor"] == "alice"
        range_f = _get_github_issue_events(
            coord_db, since="2026-11-03", until="2026-11-03",
            tz=timezone.utc, hide=False)
        assert [e["event_id"] for e in range_f["events"]] == ["e2"]
        assert range_f["events"][0]["day"] == "2026-11-03"
        type_f = _get_github_issue_events(coord_db, event_type="reopened",
                                          tz=timezone.utc, hide=False)
        assert [e["event_id"] for e in type_f["events"]] == ["e3"]
        page = _get_github_issue_events(coord_db, limit=2, offset=1,
                                        tz=timezone.utc, hide=False)
        assert page["total"] == 3 and page["returned"] == 2
        assert page["has_more"] is False

    def test_hide_bad_dates_and_missing(self, coord_db, tmp_path):
        from hub.mcp_server import _get_github_issue_events
        res = _get_github_issue_events(coord_db, hide=True, tz=timezone.utc)
        assert "acme" not in json.dumps(res).lower()
        bad = _get_github_issue_events(coord_db, since="not-a-date",
                                       tz=timezone.utc)
        assert bad["events"] == [] and "since must be a date" in bad["reason"]
        inverted = _get_github_issue_events(
            coord_db, since="2026-11-05", until="2026-11-01",
            tz=timezone.utc)
        assert inverted["events"] == [] and "after" in inverted["reason"]
        missing = _get_github_issue_events(str(tmp_path / "nope.db"))
        assert missing["events"] == [] and "not found" in missing["reason"]
        old = tmp_path / "old.db"
        c = sqlite3.connect(old)
        c.execute("CREATE TABLE repos (id INTEGER, owner TEXT, repo_name TEXT)")
        c.commit()
        c.close()
        res2 = _get_github_issue_events(str(old))
        assert res2["events"] == [] and "coordination tables" in res2["reason"]


# ── activity.v1 ──────────────────────────────────────────────────────────────

class TestActivityTool:
    def test_matches_mool_activity_export(self, coord_db, config_file):
        from hub.mcp_server import _get_activity
        config_file(None)
        got = _get_activity(coord_db, "2026-11-02", "2026-11-03",
                            tz=timezone.utc, hide=False)
        want = build_activity(coord_db, "2026-11-02", "2026-11-03",
                              tz=timezone.utc)
        assert got == want
        assert got["schema"] == "activity.v1"
        assert got["repos"][0]["repo"]["label"] == "acme/widget"
        assert any(e["number"] == 10 for e in got["repos"][0]["elements"])

    def test_repo_filter_and_allow_incomplete(self, coord_db, config_file):
        from hub.mcp_server import _get_activity
        config_file(None)
        one = _get_activity(coord_db, "2026-11-02", "2026-11-03",
                            repos=["acme/widget"], allow_incomplete=True,
                            tz=timezone.utc, hide=False)
        assert len(one["repos"]) == 1
        unknown = _get_activity(coord_db, "2026-11-02", "2026-11-03",
                                repos=["acme/nope"], tz=timezone.utc,
                                hide=False)
        assert unknown["repos"] == [] and unknown["reason"] == "not_registered"

    def test_incomplete_refused_returns_empty_with_reason(self, tmp_path,
                                                          config_file):
        from hub.mcp_server import _get_activity
        config_file(None)
        db = tmp_path / "github.db"
        store = GitStore(db)
        store.register_repo(_repo_cfg())
        store.close()
        res = _get_activity(str(db), "2026-11-02", "2026-11-03",
                            tz=timezone.utc, hide=False)
        assert res["repos"] == [] and res["reason"] == "incomplete"
        assert "note" in res

    def test_missing_bad_args_and_hide(self, coord_db, tmp_path, config_file):
        from hub.mcp_server import _get_activity
        config_file(None)
        missing = _get_activity(str(tmp_path / "nope.db"), "2026-11-02",
                                "2026-11-03", tz=timezone.utc, hide=False)
        assert missing["repos"] == [] and missing["reason"] == "no_data"
        bad = _get_activity(coord_db, "2026-11-05", "2026-11-01",
                            tz=timezone.utc, hide=False)
        assert bad["repos"] == [] and bad["reason"] == "bad_args"
        hidden = _get_activity(coord_db, "2026-11-02", "2026-11-03",
                               allow_incomplete=True, tz=timezone.utc,
                               hide=True)
        blob = json.dumps(hidden).lower()
        assert "acme" not in blob and "roadmap" not in blob
        assert hidden["repos"][0]["repo"]["label"].startswith("hidden:")
        assert hidden["repos"][0]["board"][0]["project"].startswith("hidden:")
