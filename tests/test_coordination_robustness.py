"""Coordination robustness edges (E19 W3) — synthetic fixtures, no network."""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from unittest.mock import patch

import pytest

from hub.cache.git_store import (
    GitStore, _COORDINATION_SCHEMA, _HIERARCHY_SYNC_SCHEMA, _PR_STATS_SCHEMA,
    _SCHEMA,
)
from hub.config import HubConfig, RepoConfig
from hub.harvesters.github_harvester import (
    GitHubHarvester, fetch_issue_events, fetch_issue_hierarchy,
)
from hub.integrations.github_client import GitHubClient


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()


def _graphql_response(data, errors=None):
    body = {"data": data}
    if errors:
        body["errors"] = errors
    return 200, {}, json.dumps(body).encode()


# --- Edge 1: null/empty node in project item reads -------------------------

class TestInvalidProjectNode:
    @pytest.mark.parametrize("data", [
        {"node": None},
        {"node": {}},
    ])
    def test_get_project_items_invalid_node_is_failed_read(self, data):
        client = GitHubClient("t")
        with patch.object(client, "_request",
                          return_value=_graphql_response(data)):
            assert client.get_project_items("P1") == (None, None, False)

    @pytest.mark.parametrize("data", [
        {"node": None},
        {"node": {}},
    ])
    def test_get_field_values_invalid_node_is_failed_read(self, data):
        client = GitHubClient("t")
        with patch.object(client, "_request",
                          return_value=_graphql_response(data)):
            assert client.get_project_item_field_values(
                "item-1") == (None, None, False)

    @pytest.mark.parametrize("data", [
        {"node": None},
        {"node": {}},
    ])
    def test_poll_keeps_board_and_logs(self, store, caplog, data):
        store.upsert_project_items(1, [
            {"item_id": "a", "project_id": "P1", "title": "A",
             "status": "Todo", "fields": []},
        ])
        real = GitHubClient("t")

        class Client:
            def get_repo_projects_v2(self, owner, repo):
                return [{"id": "P1", "title": "Board", "number": 4}]

            def get_project_items(self, project_id, after=None):
                return real.get_project_items(project_id, after=after)

        with patch.object(real, "_request",
                          return_value=_graphql_response(data)), \
                caplog.at_level(logging.WARNING, logger="hub"):
            GitHubHarvester(store, Client())._poll_projects(
                1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["a"]
        assert any("tablero" in r.getMessage() for r in caplog.records)


# --- Edge 2: hasNextPage true with missing/repeated cursor -----------------

class TestBadPaginationCursor:
    def _item_page(self, cursor):
        return _graphql_response({"node": {"items": {
            "nodes": [{
                "id": "a",
                "fieldValues": {
                    "pageInfo": {"hasNextPage": True, "endCursor": cursor},
                    "nodes": [],
                },
                "content": {"title": "A", "number": 1, "state": "OPEN",
                            "assignees": {"nodes": []}},
            }],
            "pageInfo": {"hasNextPage": False, "endCursor": "it1"},
        }}})

    def test_field_values_missing_cursor_is_failed_read(self):
        client = GitHubClient("t")
        with patch.object(client, "_request",
                          return_value=self._item_page(None)):
            assert client.get_project_items("P1") == (None, None, False)

    def test_field_values_repeated_cursor_is_failed_read(self):
        client = GitHubClient("t")
        page2 = _graphql_response({"node": {"fieldValues": {
            "pageInfo": {"hasNextPage": True, "endCursor": "fv1"},
            "nodes": [],
        }}})
        with patch.object(client, "_request",
                          side_effect=[self._item_page("fv1"), page2]):
            assert client.get_project_items("P1") == (None, None, False)

    @pytest.mark.parametrize("mode", ["missing", "repeated"])
    def test_items_bad_cursor_keeps_board(self, store, mode):
        store.upsert_project_items(1, [
            {"item_id": "old", "project_id": "P1", "title": "Old",
             "status": "Todo", "fields": []},
        ])

        class CursorClient:
            def __init__(self):
                self.calls = 0

            def get_repo_projects_v2(self, owner, repo):
                return [{"id": "P1", "title": "Board", "number": 4}]

            def get_project_items(self, project_id, after=None):
                self.calls += 1
                if self.calls == 1:
                    return ([{"item_id": "a", "content_type": "Issue",
                              "content_number": 1, "title": "A",
                              "status": "Todo", "fields": []}], "c1", True)
                if mode == "missing":
                    return ([], None, True)
                return ([], "c1", True)

        GitHubHarvester(store, CursorClient())._poll_projects(
            1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["old"]


# --- Edge 3: legacy cards with project_id IS NULL --------------------------

class TestLegacyNullProjectCards:
    def _insert_legacy(self, store, item_id):
        conn = store._get_conn()
        conn.execute(
            "INSERT INTO github_project_items (repo_id, item_id, project_title,"
            " content_type, content_number, title, status, updated_at,"
            " project_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (1, item_id, "Board", "Issue", 99, "Legacy", "Todo",
             "2026-10-01T00:00:00"))
        conn.commit()

    def test_pruned_only_after_complete_read_of_all_projects(self, store):
        self._insert_legacy(store, "legacy")

        class Client:
            def __init__(self):
                self.fail_second = True

            def get_repo_projects_v2(self, owner, repo):
                return [{"id": "P1", "title": "One", "number": 1},
                        {"id": "P2", "title": "Two", "number": 2}]

            def get_project_items(self, project_id, after=None):
                if project_id == "P2" and self.fail_second:
                    return None, None, False
                return ([{"item_id": project_id.lower(),
                          "content_type": "Issue", "content_number": 1,
                          "title": project_id, "status": "Todo",
                          "fields": []}], None, False)

        client = Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_board_fields=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_projects(1, "acme", "widget")
            assert [i["item_id"] for i in store.list_project_items(1)] == [
                "legacy", "p1"]

            client.fail_second = False
            h._poll_projects(1, "acme", "widget")
        items = store.list_project_items(1)
        assert {i["item_id"] for i in items} == {"p1", "p2"}
        assert all(i["project_id"] for i in items)


# --- Edge 4: hierarchy sync marker and subIssues pagination ----------------

def _issue(number, updated="2026-10-20T12:00:00Z"):
    return {
        "number": number, "title": f"Issue {number}", "state": "open",
        "user": {"login": "ownerhandle"}, "assignees": [], "labels": [],
        "created_at": "2026-10-19T12:00:00Z", "updated_at": updated,
        "body": "",
    }


class _HierarchyPollClient:
    def __init__(self, items, list_status=200):
        self.items = items
        self.list_status = list_status
        self.hierarchy_calls = []

    def list_issues(self, owner, repo, state="all", etag=None):
        if self.list_status != 200:
            return self.list_status, None, etag
        return 200, list(self.items), None

    def list_issue_comments(self, owner, repo, etag=None):
        return 304, None, etag

    def get_issue_hierarchy(self, owner, repo, numbers):
        self.hierarchy_calls.extend(numbers)
        return {n: {"parent": None, "sub_issues": [],
                    "sub_issues_total": 0} for n in numbers}

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        return 200, []


class TestHierarchySyncMarker:
    def test_overflow_beyond_cap_is_processed_in_later_polls(self, store):
        items = [_issue(n) for n in range(1, 6)]
        client = _HierarchyPollClient(items)
        h = GitHubHarvester(store, client)
        h.MAX_HIERARCHY_PER_POLL = 2
        cfg = HubConfig(reference_patterns=[], github_references=True)

        for _ in range(3):
            with patch.object(h, "_get_cached_config", return_value=cfg):
                h._poll_issues_prs(1, "acme", "widget")

        assert sorted(client.hierarchy_calls) == [1, 2, 3, 4, 5]
        # Once everything is marked, unchanged polls do not ask again.
        calls = len(client.hierarchy_calls)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
        assert len(client.hierarchy_calls) == calls

    def test_304_polls_still_drain_cached_pending_hierarchy(self, store):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-19T12:00:00Z",
             "updated_at": "2026-10-20T12:00:00Z"}
            for n in range(1, 6)])
        client = _HierarchyPollClient([], list_status=304)
        h = GitHubHarvester(store, client)
        h.MAX_HIERARCHY_PER_POLL = 2
        cfg = HubConfig(reference_patterns=[], github_references=True)

        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
            h._poll_issues_prs(1, "acme", "widget")
            h._poll_issues_prs(1, "acme", "widget")

        assert sorted(client.hierarchy_calls) == [1, 2, 3, 4, 5]

    def test_failed_batch_is_not_marked(self, store):
        store.upsert_issues(1, [{
            "number": 7, "title": "Issue 7", "state": "open",
            "created_at": "2026-10-19T12:00:00",
            "updated_at": "2026-10-20T12:00:00",
        }])
        assert [n for n, _u in store.list_issues_missing_hierarchy(1)] == [7]

        class FailingClient:
            ISSUE_HIERARCHY_BATCH = 25

            def get_issue_hierarchy(self, owner, repo, numbers):
                return None

        stored, failed = fetch_issue_hierarchy(
            store, FailingClient(), 1, "acme", "widget", [7],
            synced_updated_at={7: "2026-10-20T12:00:00"})
        assert (stored, failed) == (0, 1)
        assert [n for n, _u in store.list_issues_missing_hierarchy(1)] == [7]

        class GoodClient:
            ISSUE_HIERARCHY_BATCH = 25

            def get_issue_hierarchy(self, owner, repo, numbers):
                return {7: {"parent": None, "sub_issues": [],
                            "sub_issues_total": 0}}

        assert fetch_issue_hierarchy(
            store, GoodClient(), 1, "acme", "widget", [7],
            synced_updated_at={7: "2026-10-20T12:00:00"}) == (1, 0)
        assert store.list_issues_missing_hierarchy(1) == []


class TestSubIssuesPagination:
    def test_reads_beyond_first_100(self):
        client = GitHubClient("t")
        page1 = _graphql_response({"repository": {
            "p1": {"number": 1, "parent": None, "subIssues": {
                "totalCount": 3,
                "nodes": [
                    {"number": 11,
                     "repository": {"nameWithOwner": "acme/widget"}},
                    {"number": 12,
                     "repository": {"nameWithOwner": "acme/widget"}},
                ],
                "pageInfo": {"hasNextPage": True, "endCursor": "s1"},
            }},
        }})
        page2 = _graphql_response({"repository": {
            "issue": {"subIssues": {
                "totalCount": 3,
                "nodes": [
                    {"number": 13,
                     "repository": {"nameWithOwner": "globex/libs"}},
                ],
                "pageInfo": {"hasNextPage": False, "endCursor": "s2"},
            }},
        }})
        with patch.object(client, "_request",
                          side_effect=[page1, page2]) as req:
            res = client.get_issue_hierarchy("acme", "widget", [1])
        assert res is not None
        assert res[1]["sub_issues"] == [
            ("acme/widget", 11), ("acme/widget", 12), ("globex/libs", 13)]
        assert res[1]["sub_issues_total"] == 3
        assert req.call_count == 2
        sent = json.loads(req.call_args_list[1].kwargs["body"])
        assert sent["variables"]["after"] == "s1"
        assert sent["variables"]["owner"] == "acme"

    def test_invalid_followup_cursor_is_failure(self):
        client = GitHubClient("t")
        page1 = _graphql_response({"repository": {
            "p1": {"number": 1, "parent": None, "subIssues": {
                "totalCount": 2,
                "nodes": [{"number": 11,
                           "repository": {"nameWithOwner": "acme/widget"}}],
                "pageInfo": {"hasNextPage": True, "endCursor": "s1"},
            }},
        }})
        page2 = _graphql_response({"repository": {
            "issue": {"subIssues": {
                "totalCount": 2,
                "nodes": [],
                "pageInfo": {"hasNextPage": True, "endCursor": "s1"},
            }},
        }})
        with patch.object(client, "_request", side_effect=[page1, page2]):
            assert client.get_issue_hierarchy(
                "acme", "widget", [1]) is None


# --- Edge 5: 404/410 gone, 403/429 transient, backfill exit ----------------

class _TimelineClient:
    def __init__(self, timelines):
        self.timelines = timelines
        self.calls = []

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        self.calls.append(number)
        return self.timelines.get(number, (200, []))


class TestTimelineGoneAndTransient:
    def _seed(self, store, numbers):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-02T00:00:00Z"} for n in numbers])

    def test_404_and_410_mark_gone_once_and_not_missing(self, store, caplog):
        self._seed(store, [1, 2, 3])
        client = _TimelineClient({1: (404, None), 2: (410, None),
                                  3: (200, [])})
        with caplog.at_level(logging.WARNING, logger="hub"):
            synced, failed = fetch_issue_events(
                store, client, 1, "acme", "widget", [1, 2, 3])
        assert failed == 0 and synced == 3
        assert store.list_issues_missing_events(1) == []
        assert store.get_issue_event_sync_status(1, 1) == "gone"
        assert store.get_issue_event_sync_status(1, 2) == "gone"
        assert store.get_issue_event_sync_status(1, 3) == "synced"
        gone_logs = [r for r in caplog.records if "gone" in r.getMessage()]
        assert len(gone_logs) == 2
        # Repeating does not log or ask again through the backfill list.
        with caplog.at_level(logging.WARNING, logger="hub"):
            fetch_issue_events(store, client, 1, "acme", "widget", [1])
        assert len([r for r in caplog.records
                    if "gone" in r.getMessage()]) == 2

    def test_403_and_429_are_transient_and_retried(self, store):
        self._seed(store, [4, 5])
        client = _TimelineClient({4: (403, None), 5: (429, None)})
        synced, failed = fetch_issue_events(
            store, client, 1, "acme", "widget", [4, 5])
        assert (synced, failed) == (0, 2)
        assert store.list_issues_missing_events(1) == [5, 4]
        assert store.get_issue_event_sync_status(1, 4) is None
        client.timelines = {4: (200, []), 5: (200, [])}
        assert fetch_issue_events(
            store, client, 1, "acme", "widget", [4, 5]) == (2, 0)
        assert store.list_issues_missing_events(1) == []

    def test_backfill_exits_clean_when_elements_are_gone(self, store, capsys):
        from hub import cli
        self._seed(store, [1, 2])
        client = _TimelineClient({1: (200, []), 2: (404, None)})
        cfg = type("C", (), {"repos": [_repo_cfg()],
                             "reference_patterns": []})()
        args = argparse.Namespace(path="/Users/u/work/acme/widget",
                                  all_registered=True, limit=100)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", store.db_path):
            cli.cmd_repo_backfill_issue_events(args)  # must not SystemExit(1)
        assert store.list_issues_missing_events(1) == []
        assert sorted(client.calls) == [1, 2]
        cli_out = capsys.readouterr().out
        assert "Issue timeline" in cli_out
        # Second run: the gone element is not requested again.
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", store.db_path):
            cli.cmd_repo_backfill_issue_events(args)
        assert sorted(client.calls) == [1, 2]


class TestMigration10:
    def test_additive_and_idempotent(self, tmp_path):
        db = tmp_path / "github.db"
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.executescript(_COORDINATION_SCHEMA)
        conn.execute("ALTER TABLE github_project_items ADD COLUMN project_id TEXT")
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
                     " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 10):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at)"
            " VALUES ('/Users/u/work/acme/widget', 'github.com/acme/widget',"
            " 'acme', 'widget', '2026-10-01T10:00:00')")
        conn.execute(
            "INSERT INTO github_issue_event_sync (repo_id, item_number,"
            " event_count, fetched_at) VALUES (1, 5, 2, '2026-10-02')")
        conn.commit()
        conn.close()

        for _ in range(2):
            s = GitStore(db)
            s.close()

        conn = sqlite3.connect(db)
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_issue_event_sync)")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        old = conn.execute(
            "SELECT event_count, status FROM github_issue_event_sync"
            " WHERE repo_id = 1 AND item_number = 5").fetchone()
        conn.close()
        assert "github_issue_hierarchy_sync" in tables
        assert "status" in cols
        assert versions == list(range(1, 15))
        assert old == (2, "synced")


# --- Repos without access: check the repo before marking elements gone ---------

class TestRepoAccessBeforeGone:
    def _seed(self, store, numbers, repo_id=1):
        store.upsert_issues(repo_id, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-01T00:00:00Z",
             "updated_at": "2026-10-02T00:00:00Z"} for n in numbers])

    @pytest.mark.parametrize("repo_status", [403, 404])
    def test_inaccessible_repo_marks_nothing_and_warns_once(
            self, store, caplog, repo_status):
        self._seed(store, [1, 2, 3])
        repo_checks = []

        class Client(_TimelineClient):
            def get_repo(self, owner, repo):
                repo_checks.append((owner, repo))
                return repo_status, None, None

        client = Client({n: (404, None) for n in (1, 2, 3)})
        with caplog.at_level(logging.WARNING, logger="hub"):
            synced, failed = fetch_issue_events(
                store, client, 1, "acme", "widget", [1, 2, 3])
        assert (synced, failed) == (0, 0)
        assert repo_checks == [("acme", "widget")]
        assert store.list_issues_missing_events(1) == [3, 2, 1]
        assert store.list_issue_events_gone(1) == []
        assert all(store.get_issue_event_sync(1, n) is None
                   for n in (1, 2, 3))
        warnings = [r.getMessage() for r in caplog.records
                    if "no access to the repo" in r.getMessage()]
        assert len(warnings) == 1
        assert "acme/widget" in warnings[0]
        assert str(repo_status) in warnings[0]

    def test_accessible_repo_marks_gone_with_reason_and_date(
            self, store, caplog):
        self._seed(store, [1])

        class Client(_TimelineClient):
            def get_repo(self, owner, repo):
                return 200, {"id": 1}, None

        client = Client({1: (404, None)})
        with caplog.at_level(logging.WARNING, logger="hub"):
            synced, failed = fetch_issue_events(
                store, client, 1, "acme", "widget", [1])
        assert (synced, failed) == (1, 0)
        marker = store.get_issue_event_sync(1, 1)
        assert marker["status"] == "gone"
        assert marker["gone_reason"] == "not_found"
        assert marker["gone_at"]
        assert store.list_issues_missing_events(1) == []
        assert store.list_issue_events_gone(1) == [1]
        assert store.list_issue_events_gone(1, retryable_only=True) == []

    def test_repo_check_error_keeps_pending_and_counts_failed(self, store,
                                                              caplog):
        self._seed(store, [1, 2])

        class Client(_TimelineClient):
            def get_repo(self, owner, repo):
                return 500, None, None

        client = Client({1: (404, None), 2: (404, None)})
        with caplog.at_level(logging.WARNING, logger="hub"):
            synced, failed = fetch_issue_events(
                store, client, 1, "acme", "widget", [1, 2])
        assert (synced, failed) == (0, 2)
        assert store.list_issues_missing_events(1) == [2, 1]
        assert store.list_issue_events_gone(1) == []
        assert len([r for r in caplog.records
                    if "could not confirm access" in r.getMessage()]) == 1

    def test_backfill_reports_inaccessible_repo_and_continues_exit_zero(
            self, tmp_path, capsys, caplog):
        from hub import cli
        db = tmp_path / "github.db"
        s = GitStore(db_path=db)
        blocked = _repo_cfg(path="/Users/u/work/acme/blocked",
                            owner="acme", repo="blocked")
        visible = _repo_cfg(path="/Users/u/work/globex/visible",
                            owner="globex", repo="visible")
        blocked_id = s.register_repo(blocked)
        visible_id = s.register_repo(visible)
        self._seed(s, [1, 2], repo_id=blocked_id)
        self._seed(s, [3], repo_id=visible_id)
        s.close()

        class Client:
            def __init__(self):
                self.repo_checks = []
                self.timeline_calls = []

            def get_repo(self, owner, repo):
                self.repo_checks.append((owner, repo))
                if owner == "acme":
                    return 403, None, None
                return 200, {"id": visible_id}, None

            def list_issue_timeline(self, owner, repo, number, max_pages=10):
                self.timeline_calls.append((owner, repo, number))
                return 200, []

        client = Client()
        cfg = type("C", (), {"repos": [blocked, visible],
                             "reference_patterns": []})()
        args = argparse.Namespace(path=".", all_registered=True, limit=100)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", db), \
                caplog.at_level(logging.WARNING, logger="hub"):
            cli.cmd_repo_backfill_issue_events(args)  # must not SystemExit
        out = capsys.readouterr().out
        assert "acme/blocked" in out and "403" in out
        assert "not accessible" in out
        assert "Issue timeline: 1 elements stored." in out
        assert client.timeline_calls == [("globex", "visible", 3)]
        assert sorted(client.repo_checks) == [("acme", "blocked"),
                                              ("globex", "visible")]
        blocked_warnings = [r.getMessage() for r in caplog.records
                            if "acme/blocked" in r.getMessage()
                            and "no access" in r.getMessage()]
        assert len(blocked_warnings) == 1
        check = GitStore(db_path=db)
        try:
            assert check.list_issues_missing_events(blocked_id) == [2, 1]
            assert check.list_issue_events_gone(blocked_id) == []
            assert check.list_issues_missing_events(visible_id) == []
        finally:
            check.close()

    def test_backfill_repo_check_failure_exits_one_and_keeps_pending(
            self, tmp_path, capsys):
        from hub import cli
        db = tmp_path / "github.db"
        s = GitStore(db_path=db)
        repo = _repo_cfg()
        repo_id = s.register_repo(repo)
        self._seed(s, [1], repo_id=repo_id)
        s.close()

        class Client:
            def get_repo(self, owner, repo):
                return 500, None, None

            def list_issue_timeline(self, owner, repo, number, max_pages=10):
                raise AssertionError("must not request timelines")

        cfg = type("C", (), {"repos": [repo], "reference_patterns": []})()
        args = argparse.Namespace(path="/Users/u/work/acme/widget",
                                  all_registered=True, limit=100)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for",
                             return_value=Client()), \
                patch.object(GitStore, "DEFAULT_DB_PATH", db):
            with pytest.raises(SystemExit) as exc:
                cli.cmd_repo_backfill_issue_events(args)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "repo check failed (HTTP 500)" in out
        check = GitStore(db_path=db)
        try:
            assert check.list_issues_missing_events(repo_id) == [1]
            assert check.list_issue_events_gone(repo_id) == []
        finally:
            check.close()

    @pytest.mark.parametrize("gone_reason", [None, "access"])
    def test_gone_after_access_loss_is_retried_when_repo_answers(
            self, tmp_path, gone_reason):
        from hub import cli
        db = tmp_path / "github.db"
        s = GitStore(db_path=db)
        repo = _repo_cfg()
        repo_id = s.register_repo(repo)
        self._seed(s, [1], repo_id=repo_id)
        conn = s._get_conn()
        conn.execute(
            "INSERT INTO github_issue_event_sync (repo_id, item_number,"
            " event_count, fetched_at, status, gone_reason, gone_at)"
            " VALUES (?, 1, 0, '2026-10-01', 'gone', ?, '2026-10-01')",
            (repo_id, gone_reason))
        conn.commit()
        s.close()

        class Client:
            def __init__(self):
                self.timeline_calls = []

            def get_repo(self, owner, repo):
                return 200, {"id": 1}, None

            def list_issue_timeline(self, owner, repo, number, max_pages=10):
                self.timeline_calls.append(number)
                return 200, []

        client = Client()
        cfg = type("C", (), {"repos": [repo], "reference_patterns": []})()
        args = argparse.Namespace(path="/Users/u/work/acme/widget",
                                  all_registered=True, limit=100)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", db):
            cli.cmd_repo_backfill_issue_events(args)
        assert client.timeline_calls == [1]
        check = GitStore(db_path=db)
        try:
            assert check.list_issues_missing_events(repo_id) == []
            marker = check.get_issue_event_sync(repo_id, 1)
            assert marker["status"] == "synced"
            assert marker["gone_reason"] is None
            assert marker["gone_at"] is None
        finally:
            check.close()

    def test_gone_not_found_is_not_retried_when_repo_answers(self, tmp_path):
        from hub import cli
        db = tmp_path / "github.db"
        s = GitStore(db_path=db)
        repo = _repo_cfg()
        repo_id = s.register_repo(repo)
        self._seed(s, [1], repo_id=repo_id)
        assert s.mark_issue_events_gone(repo_id, 1) is True
        s.close()

        class Client:
            def __init__(self):
                self.repo_calls = []
                self.timeline_calls = []

            def get_repo(self, owner, repo):
                self.repo_calls.append((owner, repo))
                return 200, {"id": 1}, None

            def list_issue_timeline(self, owner, repo, number, max_pages=10):
                self.timeline_calls.append(number)
                return 200, []

        client = Client()
        cfg = type("C", (), {"repos": [repo], "reference_patterns": []})()
        args = argparse.Namespace(path="/Users/u/work/acme/widget",
                                  all_registered=True, limit=100)
        with patch("hub.config.load_config", return_value=cfg), \
                patch.object(cli, "_github_client_for", return_value=client), \
                patch.object(GitStore, "DEFAULT_DB_PATH", db):
            cli.cmd_repo_backfill_issue_events(args)
        assert client.repo_calls == []
        assert client.timeline_calls == []
        check = GitStore(db_path=db)
        try:
            marker = check.get_issue_event_sync(repo_id, 1)
            assert marker["status"] == "gone"
            assert marker["gone_reason"] == "not_found"
        finally:
            check.close()


# --- Hierarchy issues GitHub does not return ----------------------------------

class TestHierarchyAbsentIssues:
    def _seed(self, store, numbers):
        store.upsert_issues(1, [
            {"number": n, "title": f"Issue {n}", "state": "open",
             "created_at": "2026-10-19T12:00:00Z",
             "updated_at": "2026-10-20T12:00:00Z"} for n in numbers])

    def test_absent_issue_marked_processed_with_reason(self, store):
        self._seed(store, [7, 8])
        pending = dict(store.list_issues_missing_hierarchy(1))

        class Client:
            ISSUE_HIERARCHY_BATCH = 25

            def get_issue_hierarchy(self, owner, repo, numbers):
                return {7: {"parent": None, "sub_issues": [],
                            "sub_issues_total": 0}}

        stored, failed = fetch_issue_hierarchy(
            store, Client(), 1, "acme", "widget", [7, 8],
            synced_updated_at=pending)
        assert (stored, failed) == (1, 0)
        assert store.list_issues_missing_hierarchy(1) == []
        marker8 = store.get_issue_hierarchy_sync(1, 8)
        assert marker8["reason"] == "not_found"
        assert marker8["synced_updated_at"] == pending[8]
        assert store.get_issue_hierarchy_sync(1, 7)["reason"] == ""

    def test_absent_issues_free_the_poll_cap_and_are_not_requested_again(
            self, store):
        self._seed(store, [1, 2, 3])

        class Client:
            def __init__(self):
                self.hierarchy_calls = []

            def list_issues(self, owner, repo, state="all", etag=None):
                return 304, None, etag

            def list_issue_comments(self, owner, repo, etag=None):
                return 304, None, etag

            def list_issue_timeline(self, owner, repo, number, max_pages=10):
                return 200, []

            def get_issue_hierarchy(self, owner, repo, numbers):
                self.hierarchy_calls.extend(numbers)
                return {}

        client = Client()
        h = GitHubHarvester(store, client)
        h.MAX_HIERARCHY_PER_POLL = 1
        cfg = HubConfig(reference_patterns=[], github_references=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            for _ in range(4):
                h._poll_issues_prs(1, "acme", "widget")
        assert sorted(client.hierarchy_calls) == [1, 2, 3]
        assert store.list_issues_missing_hierarchy(1) == []
        assert [store.get_issue_hierarchy_sync(1, n)["reason"]
                for n in (1, 2, 3)] == ["not_found"] * 3


class TestMigration11:
    def test_additive_and_idempotent(self, tmp_path):
        db = tmp_path / "github.db"
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.executescript(_PR_STATS_SCHEMA)
        conn.executescript(_COORDINATION_SCHEMA)
        conn.executescript(_HIERARCHY_SYNC_SCHEMA)
        conn.execute("ALTER TABLE github_project_items ADD COLUMN project_id TEXT")
        conn.execute(
            "ALTER TABLE github_issue_event_sync ADD COLUMN status TEXT"
            " NOT NULL DEFAULT 'synced'")
        conn.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
            " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 11):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at)"
            " VALUES ('/Users/u/work/acme/widget', 'github.com/acme/widget',"
            " 'acme', 'widget', '2026-10-01T10:00:00')")
        conn.execute(
            "INSERT INTO github_issue_event_sync (repo_id, item_number,"
            " event_count, fetched_at, status)"
            " VALUES (1, 5, 2, '2026-10-02', 'gone')")
        conn.execute(
            "INSERT INTO github_issue_hierarchy_sync (repo_id, item_number,"
            " synced_updated_at, fetched_at)"
            " VALUES (1, 5, '2026-10-02T00:00:00', '2026-10-03')")
        conn.commit()
        conn.close()

        for _ in range(2):
            s = GitStore(db)
            s.close()

        conn = sqlite3.connect(db)
        event_cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_issue_event_sync)")}
        hierarchy_cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_issue_hierarchy_sync)")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        old_event = conn.execute(
            "SELECT event_count, status, gone_reason, gone_at"
            " FROM github_issue_event_sync"
            " WHERE repo_id = 1 AND item_number = 5").fetchone()
        old_hierarchy = conn.execute(
            "SELECT synced_updated_at, reason FROM github_issue_hierarchy_sync"
            " WHERE repo_id = 1 AND item_number = 5").fetchone()
        conn.close()
        assert {"gone_reason", "gone_at"} <= event_cols
        assert "reason" in hierarchy_cols
        assert versions == list(range(1, 15))
        assert old_event == (2, "gone", None, None)
        assert old_hierarchy == ("2026-10-02T00:00:00", None)
