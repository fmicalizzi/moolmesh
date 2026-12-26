"""Versioned activity export (E20 change 5) — synthetic fixtures, no network."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from datetime import timezone
from unittest.mock import patch

import pytest

from hub.activity import ActivityError, build_activity, dumps, event_key
from hub.cache.git_store import (
    GitStore, _PR_STATS_SCHEMA, _SCHEMA, _to_local_naive,
)
from hub.config import HubConfig, RepoConfig


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget",
              kind="code"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      kind=kind, github_enabled=True)


def _issue(number, *, title=None, state="open", author="alice",
           labels=(), assignees=(), milestone=None, created="2026-11-02T12:00:00Z",
           updated=None, closed=None, is_pr=0, pr_state=None, pr_merged=None):
    return {
        "number": number, "title": title or f"Item {number}", "state": state,
        "author": author, "assignees": json.dumps(list(assignees)),
        "labels": json.dumps(list(labels)), "milestone_number": milestone,
        "created_at": created, "updated_at": updated or created,
        "closed_at": closed, "is_pull_request": is_pr,
        "pr_state": pr_state, "pr_merged_at": pr_merged,
    }


@pytest.fixture
def seeded(tmp_path):
    db = tmp_path / ".moolmesh" / "github.db"
    db.parent.mkdir()
    store = GitStore(db_path=db)
    rid = store.register_repo(_repo_cfg())
    store.set_github_identity(rid, 1001, "acme", "widget")
    store.mark_github_sync(rid)
    store.upsert_issues(rid, [
        _issue(1, title="Closed in period", state="closed", author="alice",
               labels=["bug", "api"], assignees=["bob", "alice"],
               milestone=7, created="2026-10-20T12:00:00Z",
               updated="2026-11-02T12:00:00Z", closed="2026-11-02T12:00:00Z"),
        _issue(2, title="Updated in period", author="carol",
               created="2026-10-01T12:00:00Z", updated="2026-11-03T08:00:00Z"),
        _issue(3, title="Board moved in period", author="alice",
               created="2026-10-01T12:00:00Z", updated="2026-10-02T12:00:00Z"),
        _issue(4, title="Old untouched", state="closed", author="bob",
               created="2026-09-01T12:00:00Z", updated="2026-09-02T12:00:00Z",
               closed="2026-09-02T12:00:00Z"),
        _issue(10, title="Merged PR", state="closed", author="alice",
               labels=["feature"], assignees=[], milestone=7, is_pr=1,
               pr_state="merged", created="2026-11-01T12:00:00Z",
               updated="2026-11-02T17:00:00Z", closed="2026-11-02T17:00:00Z",
               pr_merged="2026-11-02T17:00:00Z"),
    ])
    store.upsert_milestones(rid, [{
        "number": 7, "title": "v1", "state": "open",
        "due_on": "2026-11-30T00:00:00Z", "open_issues": 1,
        "closed_issues": 1, "updated_at": "2026-11-01T00:00:00Z"}])
    store.upsert_pr_stats(rid, [{
        "number": 10, "additions": 120, "deletions": 30, "changed_files": 4,
        "updated_at": "2026-11-02T17:00:00Z",
        "closing_refs": [("acme/widget", 1), ("globex/libs", 2)],
        "closing_refs_total": 2}])
    store.upsert_projects(rid, [
        {"id": "P1", "owner": "acme", "number": 4, "title": "Board"}])
    store.upsert_project_items(rid, [
        {"item_id": "item-1", "project_id": "P1", "project_title": "Board",
         "content_type": "Issue", "content_number": 1, "title": "Closed in period",
         "status": "Done", "fields": [
             {"name": "Status", "type": "single_select", "value": "Done"},
             {"name": "Due", "type": "date", "value": "2026-11-30",
              "date": "2026-11-30"},
             {"name": "Estimate", "type": "number", "value": 3.5},
             {"name": "Notes", "type": "text", "value": "hello"},
             {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
              "iteration_id": "it1", "start_date": "2026-11-16", "duration": 14},
         ]},
        {"item_id": "item-10", "project_id": "P1", "project_title": "Board",
         "content_type": "PullRequest", "content_number": 10, "title": "Merged PR",
         "status": "In Progress", "fields": [
             {"name": "Status", "type": "single_select", "value": "In Progress"}]},
        {"item_id": "item-4", "project_id": "P1", "project_title": "Board",
         "content_type": "Issue", "content_number": 4, "title": "Old untouched",
         "status": "Done", "fields": []},
    ])
    store.replace_references(rid, 1, "body", "", [
        {"ref_type": "closing", "target_repo": "acme/widget", "target_number": 1},
        {"ref_type": "external", "target_code": "ACME-9"},
    ])
    store.replace_references(rid, 1, "title", "", [
        {"ref_type": "issue", "target_repo": "acme/widget", "target_number": 2},
    ])
    store.replace_references(rid, 4, "body", "", [
        {"ref_type": "issue", "target_repo": "acme/widget", "target_number": 1},
    ])
    store.upsert_issue_events(rid, 1, [{
        "event_id": "e1", "event_type": "closed", "field": "",
        "old_value": "open", "new_value": "closed", "actor": "alice",
        "occurred_at": "2026-11-02T12:00:00Z"}])
    store.upsert_issue_events(rid, 3, [{
        "event_id": "e3", "event_type": "status_changed", "field": "Status",
        "old_value": "Todo", "new_value": "Doing", "actor": "carol",
        "occurred_at": "2026-11-02T15:00:00Z"}])
    store.upsert_issue_events(rid, 4, [{
        "event_id": "e4", "event_type": "closed", "field": "",
        "old_value": "open", "new_value": "closed", "actor": "bob",
        "occurred_at": "2026-09-02T12:00:00Z"}])
    store.close()
    return db


def _build(db, since="2026-11-02", until="2026-11-03", **kw):
    kw.setdefault("config", HubConfig(timezone="UTC"))
    kw.setdefault("tz", timezone.utc)
    return build_activity(db, since, until, **kw)


class TestDocument:
    def test_header_and_repo_shape(self, seeded):
        doc = _build(seeded)
        assert doc["schema"] == "activity.v1"
        assert doc["schema_version"] == "1.1"
        assert doc["kind"] == "moolmesh.activity"
        assert doc["timezone"] == "UTC"
        assert doc["period"] == {"start": "2026-11-02", "end": "2026-11-03",
                                 "days": 2}
        assert len(doc["repos"]) == 1
        r = doc["repos"][0]
        assert r["repo"] == {"id": 1001, "label": "acme/widget", "kind": "code"}
        assert r["org"] == "acme"
        assert r["freshness"] == {"complete": True}
        assert r["notes"] == []

    def test_elements_selected_and_fields(self, seeded):
        r = _build(seeded)["repos"][0]
        assert [e["number"] for e in r["elements"]] == [1, 2, 3, 10]
        by_num = {e["number"]: e for e in r["elements"]}
        one = by_num[1]
        assert one["type"] == "issue" and one["state"] == "closed"
        assert one["author"] == "alice"
        assert one["assignees"] == ["alice", "bob"]
        assert one["labels"] == ["api", "bug"]
        assert one["milestone"] == {"number": 7, "title": "v1", "state": "open",
                                    "due_on": "2026-11-30T00:00:00Z"}
        assert one["created_at"] == "2026-10-20T12:00:00Z"
        assert one["closed_at"] == "2026-11-02T12:00:00Z"
        assert one["pr"] is None
        pr = by_num[10]
        assert pr["type"] == "pull_request"
        assert pr["pr"] == {
            "state": "merged", "merged_at": "2026-11-02T17:00:00Z",
            "additions": 120, "deletions": 30, "files_changed": 4,
            "closes": ["acme/widget#1", "globex/libs#2"],
        }
        # #4 is outside the period and has no event in it.
        assert 4 not in by_num

    def test_board_cards_unique_and_typed(self, seeded):
        r = _build(seeded)["repos"][0]
        # Every card of the repo's board is exported, even when its element
        # is outside the period (cross-repo and inactive cards included).
        assert [c["item_id"] for c in r["board"]] == [
            "item-1", "item-10", "item-4"]
        card = r["board"][0]
        assert card["project_id"] == "P1" and card["content_number"] == 1
        assert card["content_repo"] == ""
        assert card["status"] == "Done"
        fields = {f["name"]: f for f in card["fields"]}
        assert [f["name"] for f in card["fields"]] == sorted(fields)
        assert fields["Status"] == {"name": "Status", "type": "single_select",
                                    "value": "Done"}
        assert fields["Due"] == {"name": "Due", "type": "date",
                                 "value": "2026-11-30", "date": "2026-11-30"}
        assert fields["Estimate"]["number"] == 3.5
        assert fields["Notes"]["value"] == "hello"
        assert fields["Sprint"]["detail"] == {
            "duration": 14, "iteration_id": "it1", "start_date": "2026-11-16"}

    def test_references_and_events_filtered(self, seeded):
        r = _build(seeded)["repos"][0]
        refs = {(x["source_number"], x["source_field"], x["ref_type"],
                 x["target_number"], x["target_code"]) for x in r["references"]}
        assert refs == {
            (1, "body", "closing", 1, ""),
            (1, "body", "external", 0, "ACME-9"),
            (1, "title", "issue", 2, ""),
        }
        assert [e["item_number"] for e in r["events"]] == [1, 3]
        st = [e for e in r["events"] if e["event_type"] == "status_changed"][0]
        assert (st["field"], st["old_value"], st["new_value"], st["actor"]) == (
            "Status", "Todo", "Doing", "carol")
        assert st["occurred_at"] == "2026-11-02T15:00:00Z"

    def test_event_key_is_stable_and_event_id_is_unchanged(self, seeded):
        r = _build(seeded)["repos"][0]
        by_ev = {(e["item_number"], e["event_type"]): e for e in r["events"]}
        closed = by_ev[(1, "closed")]
        assert closed["event_id"] == "e1"
        expected = event_key("closed", "", "open", "closed", "alice",
                             "2026-11-02T12:00:00Z", "")
        assert closed["event_key"] == expected
        # Same content with another source-specific id gives the same key.
        assert event_key("closed", "", "open", "closed", "alice",
                         "2026-11-02T12:00:00Z", "") == expected
        assert event_key("closed", "", "open", "closed", "bob",
                         "2026-11-02T12:00:00Z", "") != expected
        assert closed["event_key"].startswith("k:")

    def test_schema_document_mentions_contract(self):
        root = Path(__file__).resolve().parent.parent
        import json as _json
        schema = _json.loads(
            (root / "docs/schema/activity.v1.schema.json").read_text())
        assert schema["properties"]["schema"]["const"] == "activity.v1"
        for key in ("schema", "schema_version", "kind", "timezone", "period",
                    "repos"):
            assert key in schema["required"]
        assert (root / "docs/schema/activity.v1.md").exists()
        assert (root / "docs/schema/activity.v1.es.md").exists()

    def test_deterministic_bytes(self, seeded):
        a = dumps(_build(seeded))
        b = dumps(_build(seeded))
        assert a == b
        assert a.endswith("\n")
        parsed = json.loads(a)
        assert parsed == _build(seeded)


class TestRefusals:
    def test_bad_args(self, seeded):
        for since, until in (("2026-11-04", "2026-11-03"), ("nope", "2026-11-03"),
                             ("2026-11-02", "bad")):
            with pytest.raises(ActivityError) as e:
                _build(seeded, since=since, until=until)
            assert e.value.reason == "bad_args" and e.value.exit_code == 2

    def test_not_registered_and_invalid_repo(self, seeded):
        with pytest.raises(ActivityError) as e:
            _build(seeded, repos=["acme/nope"])
        assert e.value.reason == "not_registered" and e.value.exit_code == 1
        with pytest.raises(ActivityError) as e:
            _build(seeded, repos=["bad-slug"])
        assert e.value.reason == "bad_args" and e.value.exit_code == 2

    def test_excluded_repo_answers_as_not_registered(self, seeded):
        cfg = HubConfig(timezone="UTC", exclude_repos=["acme/widget"])
        with pytest.raises(ActivityError) as e:
            _build(seeded, repos=["acme/widget"], config=cfg)
        assert e.value.reason == "not_registered"
        with pytest.raises(ActivityError) as e:
            _build(seeded, config=cfg)
        assert e.value.reason == "no_data" and e.value.exit_code == 1

    def test_missing_db(self, tmp_path):
        with pytest.raises(ActivityError) as e:
            _build(tmp_path / "none.db")
        assert e.value.reason == "no_data" and e.value.exit_code == 1

    def test_incomplete_refused_unless_allowed(self, tmp_path):
        db = tmp_path / "github.db"
        store = GitStore(db_path=db)
        rid = store.register_repo(_repo_cfg())
        store.set_github_identity(rid, 1001, "acme", "widget")
        store.mark_github_sync(rid)
        store.close()
        # last sync is "now" (2026-12-25), so a 2027 period is not covered
        with pytest.raises(ActivityError) as e:
            _build(db, since="2027-01-01", until="2027-01-02")
        assert e.value.reason == "incomplete" and e.value.exit_code == 3
        doc = _build(db, since="2027-01-01", until="2027-01-02",
                     allow_incomplete=True)
        r = doc["repos"][0]
        assert r["freshness"]["complete"] is False
        assert r["freshness"]["last_github_sync_at"]
        assert any("does not cover" in n for n in r["notes"])


class TestBoardReadFailuresFreshness:
    def test_failed_board_is_noted_without_marking_repo_incomplete(
            self, seeded):
        store = GitStore(db_path=seeded)
        store.record_project_read_failure(1, "P1", "RATE_LIMIT: quota")
        store.record_project_read_failure(1, "P1", "RATE_LIMIT: quota")
        store.close()
        doc = _build(seeded)
        r = doc["repos"][0]
        assert r["freshness"]["complete"] is True
        boards = r["freshness"]["boards"]
        assert boards["complete"] is False
        assert boards["failed"] == 1 and boards["failures"] == 2
        item = boards["items"][0]
        assert item["project_id"] == "P1" and item["project"] == "Board"
        assert item["failures"] == 2
        assert "RATE_LIMIT" in item["last_error"]
        assert "2 failed read" in item["note"]
        assert any("P1" in n and "2 failed read" in n for n in r["notes"])
        # Export still works without --allow-incomplete.
        store = GitStore(db_path=seeded)
        store.record_project_read_success(1, "P1")
        store.close()
        r2 = _build(seeded)["repos"][0]
        assert r2["freshness"] == {"complete": True}
        assert r2["notes"] == []


class TestLegacyDatabase:
    """A v1.39 github.db (migrations 1-8) has no coordination schema."""

    def _legacy_db(self, tmp_path):
        db = tmp_path / ".moolmesh" / "github.db"
        db.parent.mkdir()
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.executescript(_PR_STATS_SCHEMA)
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
                     " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 9):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at,"
            " last_github_sync_at, kind, github_id) VALUES"
            " ('/Users/u/work/acme/widget', 'github.com/acme/widget', 'acme',"
            " 'widget', '2026-10-01T10:00:00', '2026-12-31T00:00:00+00:00',"
            " 'code', 1001)")
        conn.execute(
            "INSERT INTO github_issues (repo_id, number, title, state, author,"
            " assignees, labels, created_at, updated_at, is_pull_request)"
            " VALUES (1, 5, 'Old issue', 'open', 'alice', '[]', '[]', ?, ?, 0)",
            (_to_local_naive("2026-11-02T12:00:00Z"),
             _to_local_naive("2026-11-02T13:00:00Z")))
        conn.execute(
            "INSERT INTO github_project_items (repo_id, item_id, project_title,"
            " content_type, content_number, title, status, updated_at)"
            " VALUES (1, 'legacy-1', 'Old Board', 'Issue', 5, 'Old issue',"
            " 'Todo', ?)", (_to_local_naive("2026-11-02T13:00:00Z"),))
        conn.commit()
        conn.close()
        return db

    def test_exports_without_migrating_and_keeps_coordination_empty(
            self, tmp_path):
        db = self._legacy_db(tmp_path)
        doc = _build(db)
        assert doc["schema"] == "activity.v1"
        repo = doc["repos"][0]
        assert repo["repo"] == {"id": 1001, "label": "acme/widget",
                                "kind": "code"}
        assert [e["number"] for e in repo["elements"]] == [5]
        assert repo["board"] == [{
            "item_id": "legacy-1", "project_id": "", "project": "Old Board",
            "content_type": "Issue", "content_number": 5,
            "content_repo": "", "title": "Old issue", "status": "Todo",
            "fields": [],
        }]
        assert repo["references"] == []
        assert repo["events"] == []
        assert repo["notes"] == []
        # Read-only: the export did not migrate or touch the old database.
        conn = sqlite3.connect(db)
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_project_items)")}
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        conn.close()
        assert "project_id" not in cols
        assert not {"github_references", "github_issue_events",
                    "github_project_item_fields"} & tables
        assert versions == list(range(1, 9))

    def test_cli_exports_legacy_db_exit_zero(self, tmp_path, capsys):
        from hub import cli
        db = self._legacy_db(tmp_path)
        args = argparse.Namespace(
            since="2026-11-02", until="2026-11-03", repo=[], output=None,
            allow_incomplete=False, format="json")
        with patch("pathlib.Path.home", lambda: db.parent.parent), \
                patch("hub.config.load_config",
                      lambda: HubConfig(timezone="UTC")):
            code = cli.cmd_activity_export(args)
        assert code == 0
        out = json.loads(capsys.readouterr().out)
        assert out["repos"][0]["board"][0]["project_id"] == ""
        assert out["repos"][0]["events"] == []


class TestCli:
    def _run(self, db, **kw):
        from hub import cli
        args = argparse.Namespace(
            since=kw.get("since", "2026-11-02"),
            until=kw.get("until", "2026-11-03"),
            repo=kw.get("repo", []),
            output=kw.get("output"),
            allow_incomplete=kw.get("allow_incomplete", False),
            format="json")
        cfg = HubConfig(timezone="UTC",
                        hide_project_names=kw.get("hide", False))
        with patch("pathlib.Path.home", lambda: db.parent.parent), \
             patch("hub.config.load_config", lambda: cfg):
            return cli.cmd_activity_export(args)

    def test_stdout_and_output_file(self, seeded, tmp_path, capsys,
                                    monkeypatch):
        out_file = tmp_path / "sub" / "activity.json"
        code = self._run(seeded, output=str(out_file))
        assert code == 0
        text = out_file.read_text(encoding="utf-8")
        assert json.loads(text)["schema"] == "activity.v1"
        assert capsys.readouterr().out == ""
        code = self._run(seeded)
        assert code == 0
        out = capsys.readouterr().out
        assert out == text

    def test_hide_masks_visible_labels(self, seeded, capsys):
        assert self._run(seeded, hide=True) == 0
        out = json.loads(capsys.readouterr().out)
        repo = out["repos"][0]
        assert repo["repo"]["label"].startswith("hidden:")
        assert repo["org"].startswith("hidden:")
        assert all(c["project"].startswith("hidden:")
                   for c in repo["board"])
        assert all(r["target_repo"].startswith("hidden:")
                   for r in repo["references"] if r["target_repo"])
        blob = json.dumps(out).lower()
        assert "acme/widget" not in blob
        assert "globex" not in blob

    def test_exit_codes(self, seeded, capsys):
        assert self._run(seeded, since="nope") == 2
        args_repo = ["acme/nope"]
        assert self._run(seeded, repo=args_repo) == 1
        err = capsys.readouterr().err
        assert "mool activity export:" in err
        assert self._run(seeded, since="2027-01-01", until="2027-01-02") == 3
        assert self._run(seeded, since="2027-01-01", until="2027-01-02",
                         allow_incomplete=True) == 0
        captured = capsys.readouterr()
        assert "freshness.complete = false" in captured.err

    def test_help_documents_command(self, capsys):
        from hub import cli
        with patch("sys.argv", ["mool", "activity", "export", "--help"]), \
                pytest.raises(SystemExit):
            cli.main()
        out = capsys.readouterr().out
        assert "--since" in out and "--until" in out
        assert "--repo" in out and "--allow-incomplete" in out
        assert "--reference-sources" in out
        assert "activity.v1" in out
