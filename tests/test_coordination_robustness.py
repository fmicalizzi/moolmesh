"""Coordination robustness edges (E19 W3) — synthetic fixtures, no network."""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore, _COORDINATION_SCHEMA, _SCHEMA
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
        h._config_cache = HubConfig(reference_patterns=[])

        for _ in range(3):
            h._poll_issues_prs(1, "acme", "widget")

        assert sorted(client.hierarchy_calls) == [1, 2, 3, 4, 5]
        # Once everything is marked, unchanged polls do not ask again.
        calls = len(client.hierarchy_calls)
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
        h._config_cache = HubConfig(reference_patterns=[])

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
        assert versions == list(range(1, 11))
        assert old == (2, "synced")
