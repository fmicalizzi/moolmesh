"""Status history from GitHub timeline events (E19 change 3)."""
from __future__ import annotations

import argparse
import json
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig
from hub.harvesters.github_harvester import (
    GitHubHarvester, fetch_issue_events, parse_timeline_events,
)
from hub.integrations.github_client import GitHubClient


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


def _issue(number, updated="2026-10-20T12:00:00Z"):
    return {
        "number": number, "title": f"Issue {number}", "state": "open",
        "user": {"login": "ownerhandle"}, "assignees": [], "labels": [],
        "created_at": "2026-10-19T12:00:00Z", "updated_at": updated,
        "body": "",
    }


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()


class TestTimelineClient:
    def test_paginates_until_short_page(self):
        client = GitHubClient("t")
        pages = [
            (200, {}, json.dumps([{"id": 1}, {"id": 2}]).encode()),
            (200, {}, json.dumps([{"id": 3}]).encode()),
        ]
        with patch.object(client, "_request", side_effect=pages) as req:
            status, events = client.list_issue_timeline(
                "acme", "widget", 12, per_page=2)
        assert status == 200 and [e["id"] for e in events] == [1, 2, 3]
        urls = [c.args[1] for c in req.call_args_list]
        assert "page=1" in urls[0] and "page=2" in urls[1]
        assert req.call_args.kwargs["headers"]["Accept"] == "application/vnd.github+json"

    def test_max_pages_and_failure(self):
        client = GitHubClient("t")
        page = (200, {}, json.dumps([{"id": 1}, {"id": 2}]).encode())
        with patch.object(client, "_request", side_effect=[page, page]) as req:
            _, events = client.list_issue_timeline("acme", "widget", 12,
                                                   per_page=2, max_pages=1)
        assert len(events) == 2 and req.call_count == 1
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.list_issue_timeline("acme", "widget", 12) == (500, None)


class TestParseEvents:
    def test_normalizes_closed_reopened_and_project_status(self):
        raw = [
            {"id": 1, "event": "closed", "actor": {"login": "ownerhandle"},
             "created_at": "2026-10-20T10:00:00Z"},
            {"id": 2, "event": "reopened", "actor": {"login": "alice"},
             "created_at": "2026-10-21T10:00:00Z"},
            {"id": 3, "event": "project_v2_item_status_changed",
             "project_v2_item_status": {"name": "Done"},
             "previous_status": {"name": "In Progress"},
             "field": {"name": "Status"}, "actor": {"login": "alice"},
             "created_at": "2026-10-22T10:00:00Z"},
            {"id": 4, "event": "moved_columns_in_project",
             "previous_column_name": "Todo", "column_name": "Doing",
             "actor": {"login": "ownerhandle"},
             "created_at": "2026-10-23T10:00:00Z"},
            {"id": 5, "event": "labeled", "actor": {"login": "alice"},
             "created_at": "2026-10-24T10:00:00Z"},
        ]
        events = parse_timeline_events(raw)
        assert [e["event_type"] for e in events] == [
            "closed", "reopened", "status_changed", "status_changed"]
        closed = events[0]
        assert (closed["old_value"], closed["new_value"], closed["actor"],
                closed["event_id"]) == ("open", "closed", "ownerhandle", "1")
        st = events[2]
        assert (st["field"], st["old_value"], st["new_value"], st["actor"]) == (
            "Status", "In Progress", "Done", "alice")
        mv = events[3]
        assert (mv["old_value"], mv["new_value"]) == ("Todo", "Doing")

    def test_fallback_event_id_is_deterministic(self):
        raw = [{"event": "closed", "actor": {"login": "ownerhandle"},
                "created_at": "2026-10-20T10:00:00Z"}]
        a = parse_timeline_events(raw)[0]["event_id"]
        b = parse_timeline_events(raw)[0]["event_id"]
        assert a == b and a.startswith("h:")
        raw[0]["created_at"] = "2026-10-21T10:00:00Z"
        assert parse_timeline_events(raw)[0]["event_id"] != a


class TestStoreEvents:
    EVENTS = parse_timeline_events([
        {"id": 1, "event": "closed", "actor": {"login": "ownerhandle"},
         "created_at": "2026-10-20T10:00:00Z"},
        {"id": 2, "event": "project_v2_item_status_changed",
         "project_v2_item_status": {"name": "Done"},
         "previous_status": {"name": "In Progress"},
         "field": {"name": "Status"}, "actor": {"login": "alice"},
         "created_at": "2026-10-21T10:00:00Z"},
    ])

    def test_idempotent_and_readable(self, store):
        assert store.upsert_issue_events(1, 12, self.EVENTS) == 2
        assert store.upsert_issue_events(1, 12, self.EVENTS) == 0
        rows = store.get_issue_events(1, 12)
        assert len(rows) == 2
        assert rows[0]["event_type"] == "closed"
        assert rows[1]["old_value"] == "In Progress"
        assert rows[1]["new_value"] == "Done"
        assert rows[1]["actor"] == "alice"
        assert rows[1]["occurred_at"].startswith("2026-10-2")

    def test_sync_marker_and_missing_list(self, store):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-01T00:00:00Z"} for n in (5, 7, 9)])
        assert store.list_issues_missing_events(1) == [9, 7, 5]
        store.upsert_issue_events(1, 9, self.EVENTS)
        store.mark_issue_events_synced(1, 9, 2)
        store.mark_issue_events_synced(1, 7, 0)  # zero events still synced
        assert store.list_issues_missing_events(1) == [5]
        assert store.list_issues_missing_events(1, limit=1) == [5]
        assert store.get_issue_updated_map(1)[9] is not None

    def test_cascade_on_repo_remove(self, store):
        store.upsert_issue_events(1, 12, self.EVENTS)
        store.mark_issue_events_synced(1, 12, 2)
        store.remove_repo("/Users/u/work/acme/widget")
        conn = store._get_conn()
        assert conn.execute("SELECT COUNT(*) FROM github_issue_events").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM github_issue_event_sync").fetchone()[0] == 0

    def test_missing_events_prioritize_projects_movement(self, store):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-01T00:00:00Z"} for n in (5, 7, 9)])
        store.upsert_issue_events(1, 5, [{
            "event_id": "diff:x", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Doing",
            "actor": None, "occurred_at": "2026-10-02T00:00:00Z",
            "project_id": "P1", "source": "diff"}])
        assert store.list_issues_missing_events(1) == [5, 9, 7]
        assert store.list_project_moved_missing_events(1) == [5]
        # Once its exact history is read it is no longer pending.
        store.mark_issue_events_synced(1, 5, 1)
        assert store.list_project_moved_missing_events(1) == []
        assert store.list_issues_missing_events(1) == [9, 7]

    def test_new_project_movement_after_status_read_is_picked_again(
            self, store):
        store.upsert_issues(1, [{
            "number": 12, "title": "Issue 12", "state": "open",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z"}])
        store.mark_issue_events_synced(1, 12, 0)
        store.upsert_issue_events(1, 12, [{
            "event_id": "diff:new", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Doing",
            "actor": None, "occurred_at": "2026-10-02T00:00:00Z",
            "project_id": "P1", "source": "diff"}])
        conn = store._get_conn()
        conn.execute("UPDATE github_issue_events SET fetched_at ="
                     " '2099-01-01T00:00:00+00:00'")
        conn.commit()
        assert store.list_project_moved_missing_events(1) == [12]
        # After the exact history is read later, the movement is not retried.
        store.mark_issue_events_synced(1, 12, 1)
        conn.execute("UPDATE github_issue_event_sync SET status_fetched_at ="
                     " '2099-01-02T00:00:00+00:00' WHERE repo_id = 1"
                     " AND item_number = 12")
        conn.commit()
        assert store.list_project_moved_missing_events(1) == []

    def test_all_issue_numbers_rotates_and_skips_gone(self, store):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-01T00:00:00Z"} for n in (5, 7, 9)])
        store.mark_issue_events_synced(1, 9, 0)
        assert store.list_all_issue_numbers(1) == [7, 5, 9]
        assert store.list_all_issue_numbers(1, limit=2) == [7, 5]
        store.mark_issue_events_gone(1, 7, reason="not_found")
        assert store.list_all_issue_numbers(1) == [5, 9]


class _TimelineClient:
    def __init__(self, timelines):
        self.timelines = timelines
        self.calls = []

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        self.calls.append(number)
        return self.timelines.get(number, (200, []))


class TestFetchHelper:
    def test_stores_events_and_marks_synced(self, store):
        store.upsert_issues(1, [{
            "number": n, "title": f"Issue {n}", "state": "open",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z"} for n in (5, 6)])
        client = _TimelineClient({
            5: (200, [{"id": 1, "event": "closed",
                       "actor": {"login": "ownerhandle"},
                       "created_at": "2026-10-20T10:00:00Z"}]),
            6: (200, []),
        })
        synced, failed = fetch_issue_events(store, client, 1, "acme",
                                            "widget", [5, 6])
        assert (synced, failed) == (2, 0)
        assert len(store.get_issue_events(1, 5)) == 1
        assert store.list_issues_missing_events(1) == []
        # Rerun: same rows, no duplicates.
        before = store.get_issue_events(1)
        synced, failed = fetch_issue_events(store, client, 1, "acme",
                                            "widget", [5, 6])
        assert (synced, failed) == (2, 0)
        assert store.get_issue_events(1) == before

    def test_failure_is_not_marked_synced(self, store):
        store.upsert_issues(1, [{"number": 5, "title": "x", "state": "open",
                                 "created_at": "2026-10-01T00:00:00Z",
                                 "updated_at": "2026-10-01T00:00:00Z"}])
        client = _TimelineClient({5: (500, None)})
        synced, failed = fetch_issue_events(store, client, 1, "acme",
                                            "widget", [5])
        assert (synced, failed) == (0, 1)
        assert store.list_issues_missing_events(1) == [5]

    def test_pause_between_elements(self, store):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-01T00:00:00Z"} for n in (5, 6)])
        client = _TimelineClient({5: (200, []), 6: (200, [])})
        with patch("hub.harvesters.github_harvester.time.sleep") as sleep:
            assert fetch_issue_events(store, client, 1, "acme", "widget",
                                      [5, 6], pause=0.25) == (2, 0)
        sleep.assert_called_once_with(0.25)


class _PollClient:
    def __init__(self, items, timeline=None):
        self.items = items
        self.timeline = timeline or []
        self.timeline_calls = []

    def list_issues(self, owner, repo, state="all", etag=None):
        return 200, list(self.items), None

    def list_issue_comments(self, owner, repo, etag=None):
        return 304, None, etag

    def get_issue_hierarchy(self, owner, repo, numbers):
        return {}

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        self.timeline_calls.append(number)
        return 200, list(self.timeline)


class TestHarvesterTimeline:
    def test_polls_new_and_updated_only(self, store):
        timeline = [{"id": 1, "event": "closed",
                     "actor": {"login": "ownerhandle"},
                     "created_at": "2026-10-20T10:00:00Z"}]
        client = _PollClient([_issue(12)], timeline)
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_status_history=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
            assert client.timeline_calls == [12]
            rows = store.get_issue_events(1, 12)
            assert len(rows) == 1 and rows[0]["event_type"] == "closed"

            # Unchanged item: no new timeline call, no duplicate rows.
            h._poll_issues_prs(1, "acme", "widget")
            assert client.timeline_calls == [12]
            assert len(store.get_issue_events(1, 12)) == 1

            # Updated item: timeline is read again; existing event is not duplicated.
            client.items = [_issue(12, updated="2026-10-22T12:00:00Z")]
            client.timeline = timeline + [{
                "id": 2, "event": "reopened", "actor": {"login": "alice"},
                "created_at": "2026-10-22T10:00:00Z"}]
            h._poll_issues_prs(1, "acme", "widget")
        assert client.timeline_calls == [12, 12]
        assert [r["event_type"] for r in store.get_issue_events(1, 12)] == [
            "closed", "reopened"]

    def test_reads_project_moved_pending_item_on_304(self, store):
        store.upsert_issues(1, [{
            "number": 12, "title": "Issue 12", "state": "open",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z"}])
        store.upsert_issue_events(1, 12, [{
            "event_id": "diff:moved", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Doing",
            "actor": None, "occurred_at": "2026-10-20T12:00:00Z",
            "project_id": "P1", "source": "diff"}])

        class _NotModifiedClient(_PollClient):
            def list_issues(self, owner, repo, state="all", etag=None):
                return 304, None, etag

        client = _NotModifiedClient([])
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config",
                          return_value=HubConfig(github_status_history=True)):
            h._poll_issues_prs(1, "acme", "widget")
        assert client.timeline_calls == [12]
        assert store.get_issue_event_sync(1, 12)["status_fetched_at"]
        assert store.list_project_moved_missing_events(1) == []


class TestBackfillCommand:
    def _seed(self, store, numbers):
        store.upsert_issues(1, [{
            "number": n, "title": f"Issue {n}", "state": "closed",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-02T00:00:00Z"} for n in numbers])

    def _run(self, store, client, **kw):
        from hub import cli
        cfg = type("C", (), {"repos": [_repo_cfg()], "reference_patterns": []})()
        args = argparse.Namespace(path="/Users/u/work/acme/widget",
                                  all_registered=kw.get("all_registered", True),
                                  limit=kw.get("limit", 100),
                                  pause=kw.get("pause", 0.0),
                                  all_items=kw.get("all_items", False))
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", store.db_path):
            cli.cmd_repo_backfill_issue_events(args)

    def test_limit_resume_and_help(self, store, capsys):
        self._seed(store, range(1, 6))
        client = _TimelineClient({
            n: (200, [{"id": n, "event": "closed",
                       "actor": {"login": "ownerhandle"},
                       "created_at": "2026-10-02T00:00:00Z"}])
            for n in range(1, 6)})
        self._run(store, client, limit=3)
        assert len(store.list_issues_missing_events(1)) == 2
        self._run(store, client, limit=3)
        assert store.list_issues_missing_events(1) == []
        self._run(store, client, limit=3)  # nothing left: no calls
        assert sorted(client.calls) == [1, 2, 3, 4, 5]
        assert "Issue timeline" in capsys.readouterr().out

        from hub import cli
        with patch("sys.argv", ["mool", "repo", "backfill-issue-events",
                                "--help"]), pytest.raises(SystemExit):
            cli.main()
        out = capsys.readouterr().out
        assert "--limit" in out and "--all-registered" in out
        assert "--missing" in out and "--all" in out and "--pause" in out
        assert "Idempotent" in out

    def test_all_re_reads_every_element_and_pause(self, store, capsys):
        self._seed(store, range(1, 5))
        client = _TimelineClient({
            n: (200, [{"id": n, "event": "closed",
                       "actor": {"login": "ownerhandle"},
                       "created_at": "2026-10-02T00:00:00Z"}])
            for n in range(1, 5)})
        # Pre-mark 1..3 as synced: --missing would skip them, --all reads all.
        for n in (1, 2, 3):
            store.mark_issue_events_synced(1, n, 1)
        self._run(store, client, all_items=True, limit=10, pause=0.01)
        assert sorted(client.calls) == [1, 2, 3, 4]
        # A second --all run rotates over cached elements again.
        client.calls.clear()
        self._run(store, client, all_items=True, limit=2)
        assert len(client.calls) == 2
        assert store.list_issues_missing_events(1) == []

    def test_pause_between_elements_across_repos(self, store, capsys):
        rid2 = store.register_repo(_repo_cfg(
            "/Users/u/work/acme/gadget", repo="gadget"))
        self._seed(store, [1])
        store.upsert_issues(rid2, [{
            "number": 2, "title": "Issue 2", "state": "closed",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-02T00:00:00Z"}])
        client = _TimelineClient({1: (200, []), 2: (200, [])})
        from hub import cli
        cfg = type("C", (), {"repos": [
            _repo_cfg(),
            _repo_cfg("/Users/u/work/acme/gadget", repo="gadget")],
            "reference_patterns": []})()
        args = argparse.Namespace(
            path="/Users/u/work/acme/widget", all_registered=True,
            limit=10, pause=0.5, all_items=False)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", store.db_path), \
                patch("time.sleep") as sleep:
            cli.cmd_repo_backfill_issue_events(args)
        assert sorted(client.calls) == [1, 2]
        # one element per repo: the only pause is at the repo boundary
        assert [c.args[0] for c in sleep.call_args_list] == [0.5]

    def test_failure_exits_nonzero_and_keeps_missing(self, store, capsys):
        self._seed(store, [1, 2])
        client = _TimelineClient({1: (200, []), 2: (500, None)})
        with pytest.raises(SystemExit) as exc:
            self._run(store, client)
        assert exc.value.code == 1
        assert store.list_issues_missing_events(1) == [2]
