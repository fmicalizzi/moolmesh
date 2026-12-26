"""Fase 5b operations: GraphQL quota handling, board failures, movement priority.

Synthetic acme fixtures only; no network.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from unittest.mock import patch

import pytest

from hub.cache.git_store import (
    GitStore, _COORDINATION_SCHEMA, _PR_STATS_SCHEMA, _SCHEMA,
)
from hub.config import HubConfig, RepoConfig
from hub.harvesters.github_harvester import GitHubHarvester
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


def _gql(body, headers=None):
    return 200, headers or {}, json.dumps(body).encode()


class TestGraphQLRateLimit:
    def test_rate_limit_error_blocks_until_reset_without_leaking_token(self):
        client = GitHubClient("secret-token-value")
        reset = int(time.time()) + 300
        response = _gql(
            {"errors": [{"type": "RATE_LIMIT",
                         "code": "graphql_rate_limit",
                         "message": "API rate limit already exceeded"}]},
            {"X-RateLimit-Remaining": "0",
             "X-RateLimit-Reset": str(reset)})
        with patch.object(client, "_request", return_value=response):
            assert client.graphql("{ viewer { login } }") is None
        assert 0 < client.graphql_blocked_seconds() <= 300
        err = client.graphql_last_error()
        assert "RATE_LIMIT" in err
        assert "secret-token-value" not in err

    def test_blocked_token_short_circuits_without_request(self):
        client = GitHubClient("t")
        reset = int(time.time()) + 300
        rate = _gql(
            {"errors": [{"type": "RATE_LIMIT", "message": "limit"}]},
            {"X-RateLimit-Remaining": "0",
             "X-RateLimit-Reset": str(reset)})
        with patch.object(client, "_request", return_value=rate) as req:
            assert client.graphql("{ x }") is None
            assert client.graphql("{ y }") is None
        assert req.call_count == 1
        assert client.graphql_last_error()

    def test_success_clears_error_and_partial_errors_keep_data(self):
        client = GitHubClient("t")
        ok = _gql({"data": {"viewer": {"login": "acme"}}})
        with patch.object(client, "_request", return_value=ok):
            assert client.graphql("{ x }") == {"viewer": {"login": "acme"}}
        assert client.graphql_last_error() == ""

        partial = _gql(
            {"data": {"organization": None, "user": {"login": "acme"}},
             "errors": [{"type": "NOT_FOUND",
                         "message": "Could not resolve to an Organization"}]})
        with patch.object(client, "_request", return_value=partial):
            assert client.graphql("{ x }", allow_partial=True) == {
                "organization": None, "user": {"login": "acme"}}
            assert client.graphql_last_error() == ""


class _BoardClient:
    def __init__(self, items=None, fail=False, blocked=0.0):
        self.items = items if items is not None else [{
            "item_id": "a", "project_id": "P1", "project_title": "Board",
            "content_type": "Issue", "content_number": 1, "title": "A",
            "status": "Todo",
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Todo"}]}]
        self.fail = fail
        self.blocked = blocked
        self.repo_calls = 0
        self.item_calls = 0
        self.last_error = ""

    def graphql_blocked_seconds(self, owner=None):
        return self.blocked

    def graphql_last_error(self, owner=None):
        return self.last_error

    def get_repo_projects_v2(self, owner, repo):
        self.repo_calls += 1
        return [{"id": "P1", "title": "Board", "number": 4}]

    def get_owner_projects_v2(self, owner):
        return []

    def get_project_items(self, project_id, after=None):
        self.item_calls += 1
        if self.fail:
            return None, None, False
        return list(self.items), None, False


class TestBoardFailuresHarvester:
    def test_failure_is_counted_kept_and_cleared_on_success(self, store,
                                                            caplog):
        old = {"item_id": "old", "project_id": "P1", "title": "Old",
               "status": "Todo", "fields": []}
        store.upsert_project_items(1, [old])
        client = _BoardClient(fail=True)
        client.last_error = "RATE_LIMIT: quota"
        h = GitHubHarvester(store, client)
        with caplog.at_level(logging.WARNING, logger="hub"):
            h._poll_projects(1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["old"]
        failed = store.list_failed_projects(1)
        assert failed[0]["project_id"] == "P1"
        assert failed[0]["failures"] == 1
        assert "RATE_LIMIT" in failed[0]["last_error"]
        assert any("RATE_LIMIT" in r.getMessage() for r in caplog.records)

        h._poll_projects(1, "acme", "widget")
        assert store.list_failed_projects(1)[0]["failures"] == 2

        client.fail = False
        h._poll_projects(1, "acme", "widget")
        assert store.list_failed_projects(1) == []
        assert store.get_project_read_state(1, "P1")[
            "last_read_ok_at"]

    def test_blocked_token_skips_calls_and_marks_stored_board_failed(
            self, store):
        store.upsert_projects(1, [{"id": "P1", "title": "Board",
                                   "number": 4}])
        client = _BoardClient(blocked=120.0)
        h = GitHubHarvester(store, client)
        h._poll_projects(1, "acme", "widget")
        assert client.repo_calls == 0 and client.item_calls == 0
        failed = store.list_failed_projects(1)
        assert failed[0]["failures"] == 1
        assert "rate limit" in failed[0]["last_error"].lower()

    def test_owner_list_failure_marks_stored_board_failed(self, store):
        store.upsert_projects(1, [{"id": "P1", "title": "Board",
                                   "number": 4}])
        client = _BoardClient()
        client.get_repo_projects_v2 = lambda owner, repo: []
        client.get_owner_projects_v2 = lambda owner: None
        client.last_error = "HTTP 500"
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config",
                          return_value=HubConfig(github_board_fields=True)):
            h._poll_projects(1, "acme", "widget")
        failed = store.list_failed_projects(1)
        assert failed and failed[0]["project_id"] == "P1"
        assert failed[0]["failures"] == 1
        assert "500" in failed[0]["last_error"]
        # owner list recovers: the board is read and the failure clears
        client.get_owner_projects_v2 = lambda owner: [
            {"id": "P1", "title": "Board", "number": 4}]
        h2 = GitHubHarvester(store, client)
        with patch.object(h2, "_get_cached_config",
                          return_value=HubConfig(github_board_fields=True)):
            h2._poll_projects(1, "acme", "widget")
        assert store.list_failed_projects(1) == []

    def test_repo_linked_projects_discovered_once_per_ttl(self, store):
        client = _BoardClient()
        h = GitHubHarvester(store, client)
        h._poll_projects(1, "acme", "widget")
        h._poll_projects(1, "acme", "widget")
        assert client.repo_calls == 1
        assert client.item_calls == 2  # cards still polled every cycle

    def test_upsert_projects_preserves_failure_state(self, store):
        store.upsert_projects(1, [{"id": "P1", "title": "Board",
                                   "number": 4}])
        store.record_project_read_failure(1, "P1", "boom")
        store.upsert_projects(1, [{"id": "P1", "title": "Board",
                                   "number": 4}])
        assert store.list_failed_projects(1)[0]["failures"] == 1
        assert store.list_failed_projects(1)[0]["last_error"] == "boom"


class TestMigration13:
    def test_additive_and_idempotent(self, tmp_path):
        db = tmp_path / "github.db"
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.executescript(_PR_STATS_SCHEMA)
        conn.executescript(_COORDINATION_SCHEMA)
        conn.execute("ALTER TABLE github_project_items ADD COLUMN project_id TEXT")
        conn.execute("ALTER TABLE github_project_items ADD COLUMN content_repo"
                     " TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE github_issue_events ADD COLUMN project_id TEXT"
                     " NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE github_issue_events ADD COLUMN source TEXT"
                     " NOT NULL DEFAULT 'timeline'")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN status TEXT"
                     " NOT NULL DEFAULT 'synced'")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN gone_reason TEXT")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN gone_at TEXT")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN"
                     " status_fetched_at TEXT")
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
                     " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 13):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at)"
            " VALUES ('/Users/u/work/acme/widget', 'github.com/acme/widget',"
            " 'acme', 'widget', '2026-10-01T10:00:00')")
        conn.execute(
            "INSERT INTO github_projects (repo_id, project_id, owner, number,"
            " title, synced_at) VALUES (1, 'P1', 'acme', 4, 'Board',"
            " '2026-10-01')")
        conn.commit()
        conn.close()

        for _ in range(2):
            s = GitStore(db)
            s.close()
        conn = sqlite3.connect(db)
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_projects)")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        row = conn.execute(
            "SELECT project_id, title, read_failures, last_read_error"
            " FROM github_projects WHERE repo_id = 1").fetchone()
        conn.close()
        assert {"read_failures", "last_read_error", "last_failure_at",
                "last_read_ok_at"} <= cols
        assert versions == list(range(1, 15))
        assert row == ("P1", "Board", 0, "")
