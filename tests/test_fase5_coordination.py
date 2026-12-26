"""Fase 5 coordination gaps (W1) — synthetic acme fixtures, no network."""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from hub import localtime
from hub.activity import ActivityError, build_activity
from hub.cache.git_store import (
    GitStore, _COORDINATION_SCHEMA, _HIERARCHY_SYNC_SCHEMA, _PR_STATS_SCHEMA,
    _SCHEMA,
)
from hub.config import HubConfig, RepoConfig
from hub.harvesters.github_harvester import (
    GitHubHarvester, fetch_issue_events, parse_status_history_events,
)
from hub.integrations.github_client import GitHubClient


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


def _issue(number, *, title=None, state="open", updated="2026-11-02T12:00:00Z"):
    return {
        "number": number, "title": title or f"Issue {number}", "state": state,
        "author": "alice", "assignees": "[]", "labels": "[]",
        "milestone_number": None, "created_at": "2026-10-01T12:00:00Z",
        "updated_at": updated, "closed_at": None, "is_pull_request": 0,
        "pr_state": None, "pr_merged_at": None,
    }


def _gql(data, errors=None):
    body = {"data": data}
    if errors:
        body["errors"] = errors
    return 200, {}, json.dumps(body).encode()


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()


# ── Point 1: Projects v2 status history ────────────────────────────────────

class TestStatusHistoryClient:
    def test_graphql_status_history_paginates_and_queries_item_type(self):
        client = GitHubClient("t")
        first = _gql({"repository": {"issue": {"timelineItems": {
            "nodes": [{
                "__typename": "ProjectV2ItemStatusChangedEvent",
                "id": "PVTE_1", "createdAt": "2026-11-01T10:00:00Z",
                "previousStatus": "Todo", "status": "Doing",
                "actor": {"login": "alice"},
                "project": {"id": "P1", "title": "Roadmap"},
            }],
            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
        }}, "pullRequest": None}})
        second = _gql({"repository": {"issue": {"timelineItems": {
            "nodes": [{
                "__typename": "ProjectV2ItemStatusChangedEvent",
                "id": "PVTE_2", "createdAt": "2026-11-02T10:00:00Z",
                "previousStatus": "Doing", "status": "Done",
                "actor": {"login": "bob"},
                "project": {"id": "P1", "title": "Roadmap"},
            }],
            "pageInfo": {"hasNextPage": False, "endCursor": "c2"},
        }}, "pullRequest": None}})
        with patch.object(client, "_request",
                          side_effect=[first, second]) as req:
            events = client.get_issue_status_history("acme", "widget", 7)
        assert [e["id"] for e in events] == ["PVTE_1", "PVTE_2"]
        q1 = json.loads(req.call_args_list[0].kwargs["body"])
        q2 = json.loads(req.call_args_list[1].kwargs["body"])
        assert "PROJECT_V2_ITEM_STATUS_CHANGED_EVENT" in q1["query"]
        assert "previousStatus" in q1["query"] and "createdAt" in q1["query"]
        assert "pullRequest(number: $number)" in q1["query"]
        assert "after" not in q1["variables"]
        assert q2["variables"]["after"] == "c1"
        assert q2["variables"]["number"] == 7

    def test_graphql_status_history_pull_request_and_failures(self):
        client = GitHubClient("t")
        pr = _gql({"repository": {"issue": None, "pullRequest": {
            "timelineItems": {
                "nodes": [{"__typename": "ProjectV2ItemStatusChangedEvent",
                           "id": "PVTE_3",
                           "createdAt": "2026-11-02T10:00:00Z",
                           "previousStatus": "Todo", "status": "Done",
                           "actor": None,
                           "project": {"id": "P1", "title": "Road"}}],
                "pageInfo": {"hasNextPage": False, "endCursor": None}}}}})
        with patch.object(client, "_request", return_value=pr):
            events = client.get_issue_status_history("acme", "widget", 8)
        assert [e["id"] for e in events] == ["PVTE_3"]
        bad_cursor = _gql({"repository": {"issue": {"timelineItems": {
            "nodes": [], "pageInfo": {"hasNextPage": True,
                                      "endCursor": None}}},
            "pullRequest": None}})
        with patch.object(client, "_request", return_value=bad_cursor):
            assert client.get_issue_status_history("acme", "widget", 8) is None
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.get_issue_status_history("acme", "widget", 8) is None

    def test_parse_status_history_events(self):
        events = parse_status_history_events([
            {"__typename": "ProjectV2ItemStatusChangedEvent",
             "id": "PVTE_1", "createdAt": "2026-11-01T10:00:00Z",
             "previousStatus": "Todo", "status": "Done",
             "actor": {"login": "alice"},
             "project": {"id": "P1", "title": "Roadmap"}},
            {"__typename": "AssignedEvent", "id": "X"},
        ])
        assert events == [{
            "event_id": "PVTE_1", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Done",
            "actor": "alice", "occurred_at": "2026-11-01T10:00:00Z",
            "project_id": "P1", "source": "graphql",
        }]


class _StatusTimelineClient:
    def __init__(self, statuses, timeline=None):
        self.statuses = statuses
        self.timeline = timeline
        self.status_calls = []

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        if self.timeline is not None:
            return 200, list(self.timeline)
        return 200, []

    def get_issue_status_history(self, owner, repo, number, max_pages=10):
        self.status_calls.append(number)
        return self.statuses.get(number)


class TestStatusHistoryStore:
    def test_fetch_merges_rest_and_graphql_and_marks_status_synced(self, store):
        store.upsert_issues(1, [_issue(7)])
        rest = [{"id": 1, "event": "closed",
                 "actor": {"login": "alice"},
                 "created_at": "2026-11-02T12:00:00Z"},
                {"id": 9, "event": "project_v2_item_status_changed",
                 "project_v2_item_status": {"name": "Done"},
                 "previous_status": {"name": "Todo"},
                 "field": {"name": "Status"}, "project_id": 77,
                 "actor": {"login": "alice"},
                 "created_at": "2026-11-02T11:00:00Z"}]
        graph = [{"__typename": "ProjectV2ItemStatusChangedEvent",
                  "id": "PVTE_9",
                  "createdAt": "2026-11-02T11:00:00Z",
                  "previousStatus": "Todo", "status": "Done",
                  "actor": {"login": "bob"},
                  "project": {"id": "P1", "title": "Roadmap"}}]
        client = _StatusTimelineClient({7: graph}, timeline=rest)
        synced, failed = fetch_issue_events(store, client, 1, "acme",
                                            "widget", [7])
        assert (synced, failed) == (1, 0)
        rows = store.get_issue_events(1, 7)
        assert [r["event_type"] for r in rows] == ["status_changed", "closed"]
        status = [r for r in rows if r["event_type"] == "status_changed"][0]
        assert status["source"] == "graphql"
        assert status["project_id"] == "P1"
        assert status["actor"] == "bob"
        assert status["old_value"] == "Todo" and status["new_value"] == "Done"
        closed = [r for r in rows if r["event_type"] == "closed"][0]
        assert closed["source"] == "timeline"
        assert store.get_issue_event_sync(1, 7)["status_fetched_at"]
        assert store.list_issues_missing_events(1) == []

    def test_graphql_failure_keeps_status_pending_for_retry(self, store):
        store.upsert_issues(1, [_issue(7)])
        client = _StatusTimelineClient({7: None})
        assert fetch_issue_events(store, client, 1, "acme", "widget", [7]) == (
            1, 0)
        marker = store.get_issue_event_sync(1, 7)
        assert marker["status"] == "synced"
        assert marker["status_fetched_at"] is None
        assert store.list_issues_missing_events(1) == [7]
        client.statuses = {7: []}
        assert fetch_issue_events(store, client, 1, "acme", "widget", [7]) == (
            1, 0)
        assert store.list_issues_missing_events(1) == []


class TestDiffEvents:
    def _seed(self, store, repo_id=1, content_repo="acme/widget",
              content_number=7):
        store.upsert_projects(repo_id, [
            {"id": "P1", "owner": "acme", "number": 4, "title": "Roadmap"}])
        if content_repo == "acme/widget" and content_number == 7:
            store.upsert_issues(repo_id, [_issue(7)])
        store.upsert_project_items(repo_id, [{
            "item_id": "item-7", "project_id": "P1", "project_title": "Roadmap",
            "content_type": "Issue", "content_number": content_number,
            "content_repo": content_repo, "title": "Issue 7",
            "status": "Todo", "fields": [
                {"name": "Status", "type": "single_select", "value": "Todo"},
                {"name": "Priority", "type": "single_select",
                 "value": "High"},
                {"name": "Sprint", "type": "iteration",
                 "value": "Sprint 1", "iteration_id": "it1"},
                {"name": "Due", "type": "date", "value": "2026-11-01"},
            ]}], prune=True, project_ids=["P1"])
        # First read never emits history.
        assert store.get_issue_events(repo_id, content_number) == []

    def _update(self, store, repo_id=1, content_repo="acme/widget",
                content_number=7, status="Done", priority="Low",
                sprint="Sprint 2"):
        store.upsert_project_items(repo_id, [{
            "item_id": "item-7", "project_id": "P1", "project_title": "Roadmap",
            "content_type": "Issue", "content_number": content_number,
            "content_repo": content_repo, "title": "Issue 7",
            "status": status, "fields": [
                {"name": "Status", "type": "single_select", "value": status},
                {"name": "Priority", "type": "single_select",
                 "value": priority},
                {"name": "Sprint", "type": "iteration", "value": sprint,
                 "iteration_id": "it2"},
                {"name": "Due", "type": "date", "value": "2026-11-09"},
            ]}])

    def test_option_field_changes_become_diff_events_and_ignore_other_types(
            self, store):
        self._seed(store)
        self._update(store)
        events = store.get_issue_events(1, 7)
        assert len(events) == 3
        assert {e["field"] for e in events} == {"Status", "Priority", "Sprint"}
        assert all(e["event_type"] == "status_changed" for e in events)
        assert all(e["source"] == "diff" and e["actor"] is None for e in events)
        assert all(e["project_id"] == "P1" for e in events)
        by_field = {e["field"]: e for e in events}
        assert (by_field["Status"]["old_value"],
                by_field["Status"]["new_value"]) == ("Todo", "Done")
        assert (by_field["Priority"]["old_value"],
                by_field["Priority"]["new_value"]) == ("High", "Low")
        assert (by_field["Sprint"]["old_value"],
                by_field["Sprint"]["new_value"]) == ("Sprint 1", "Sprint 2")
        # Re-reading the same board adds nothing.
        self._update(store)
        assert len(store.get_issue_events(1, 7)) == 3
        # The card row carries its content repo.
        items = store.list_project_items(1)
        assert items[0]["content_repo"] == "acme/widget"

    def test_diff_event_exported_in_activity_v1(self, store, tmp_path):
        self._seed(store)
        self._update(store)
        store.mark_github_sync(1)
        ev = store.get_issue_events(1, 7)[0]
        day = localtime.local_day(ev["occurred_at"], timezone.utc)
        store.close()
        doc = build_activity(
            store.db_path, day, day, allow_incomplete=True, tz=timezone.utc,
            config=HubConfig(timezone="UTC"))
        repo = doc["repos"][0]
        assert [e["number"] for e in repo["elements"]] == [7]
        events = repo["events"]
        assert len(events) == 3
        status = [e for e in events if e["field"] == "Status"][0]
        assert status["source"] == "diff" and status["actor"] is None
        assert status["project_id"] == "P1"
        assert status["project"] == "Roadmap"
        assert status["old_value"] == "Todo" and status["new_value"] == "Done"

    def test_diff_event_goes_to_registered_content_repo(self, store):
        other_path = "/Users/u/work/acme/libs"
        rid2 = store.register_repo(_repo_cfg(other_path, "acme", "libs"))
        self._seed(store, repo_id=1, content_repo="acme/libs",
                   content_number=42)
        self._update(store, repo_id=1, content_repo="acme/libs",
                     content_number=42)
        assert store.get_issue_events(1, 42) == []
        events = store.get_issue_events(rid2, 42)
        assert [e["source"] for e in events] == [
            "diff", "diff", "diff"]
        assert {e["project_id"] for e in events} == {"P1"}

    def test_unregistered_content_repo_is_not_attributed_to_board_repo(
            self, store):
        self._seed(store, content_repo="globex/missing", content_number=42)
        self._update(store, content_repo="globex/missing", content_number=42)
        assert store.get_issue_events(1, 42) == []

    def test_linked_project_emits_diff_only_from_home_copy(self, store):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        store.upsert_projects(1, [{"id": "P1", "owner": "acme", "number": 4,
                                   "title": "Roadmap"}])
        store.upsert_projects(rid2, [{"id": "P1", "owner": "acme", "number": 4,
                                      "title": "Roadmap"}])
        base = {
            "item_id": "item-7", "project_id": "P1",
            "project_title": "Roadmap", "content_type": "Issue",
            "content_number": 7, "content_repo": "acme/widget",
            "title": "Issue 7", "status": "Todo",
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Todo"}],
        }
        for rid in (1, rid2):
            store.upsert_project_items(rid, [base])
        changed = dict(base, status="Done", fields=[
            {"name": "Status", "type": "single_select", "value": "Done"}])
        # A non-home copy updates its card but emits no event.
        store.upsert_project_items(rid2, [changed])
        assert store.get_issue_events(1, 7) == []
        store.upsert_project_items(1, [changed])
        events = store.get_issue_events(1, 7)
        assert len(events) == 1 and events[0]["source"] == "diff"

    def test_legacy_card_first_read_does_not_invent_diff_events(self, store):
        conn = sqlite3.connect(store.db_path)
        conn.execute(
            """INSERT INTO github_project_items
               (repo_id, item_id, project_title, content_type, content_number,
                title, status, updated_at, project_id)
               VALUES (1, 'legacy-1', 'Roadmap', 'Issue', 7, 'Issue 7',
                       'Todo', '2026-11-01T00:00:00', NULL)""")
        conn.commit()
        conn.close()
        store.upsert_projects(1, [{"id": "P1", "owner": "acme", "number": 4,
                                   "title": "Roadmap"}])
        store.upsert_issues(1, [_issue(7)])
        store.upsert_project_items(1, [{
            "item_id": "legacy-1", "project_id": "P1",
            "project_title": "Roadmap", "content_type": "Issue",
            "content_number": 7, "content_repo": "acme/widget",
            "title": "Issue 7", "status": "Todo",
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Todo"}]}], prune=True, project_ids=["P1"])
        assert store.get_issue_events(1, 7) == []
        # A real change after the baseline is captured.
        store.upsert_project_items(1, [{
            "item_id": "legacy-1", "project_id": "P1",
            "project_title": "Roadmap", "content_type": "Issue",
            "content_number": 7, "content_repo": "acme/widget",
            "title": "Issue 7", "status": "Done",
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Done"}]}])
        events = store.get_issue_events(1, 7)
        assert len(events) == 1
        assert (events[0]["old_value"], events[0]["new_value"],
                events[0]["source"]) == ("Todo", "Done", "diff")

    def test_late_graphql_event_replaces_matching_diff_event(self, store):
        self._seed(store)
        self._update(store)
        diff = [e for e in store.get_issue_events(1, 7)
                if e["field"] == "Status"][0]
        occurred = (datetime.fromisoformat(diff["occurred_at"])
                    + timedelta(seconds=20)).isoformat(timespec="seconds")
        store.upsert_issue_events(1, 7, [{
            "event_id": "PVTE_500", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Done",
            "actor": "bob", "occurred_at": occurred,
            "project_id": "P1", "source": "graphql"}])
        status = [e for e in store.get_issue_events(1, 7)
                  if e["field"] == "Status"]
        assert len(status) == 1
        assert status[0]["event_id"] == "PVTE_500"
        assert status[0]["source"] == "graphql" and status[0]["actor"] == "bob"


# ── Point 2: organization/user Projects v2 ─────────────────────────────────

class TestOwnerProjectsClient:
    def test_org_projects_paginate_with_partial_errors(self):
        client = GitHubClient("t")
        first = _gql({
            "organization": {"projectsV2": {
                "nodes": [{"id": "P1", "title": "Roadmap", "number": 1}],
                "pageInfo": {"hasNextPage": True, "endCursor": "c1"}}},
            "user": None,
        }, errors=[{"message": "Could not resolve to a User"}])
        second = _gql({
            "organization": {"projectsV2": {
                "nodes": [{"id": "P2", "title": "Backlog", "number": 2}],
                "pageInfo": {"hasNextPage": False, "endCursor": "c2"}}},
            "user": None,
        })
        with patch.object(client, "_request",
                          side_effect=[first, second]) as req:
            projects = client.get_owner_projects_v2("acme")
        assert [p["id"] for p in projects] == ["P1", "P2"]
        q1 = json.loads(req.call_args_list[0].kwargs["body"])
        q2 = json.loads(req.call_args_list[1].kwargs["body"])
        assert "organization(login: $login)" in q1["query"]
        assert "user(login: $login)" in q1["query"]
        assert "projectsV2(first: 100" in q1["query"]
        assert q1["variables"] == {"login": "acme"}
        assert q2["variables"]["after"] == "c1"

    def test_user_projects_and_failures(self):
        client = GitHubClient("t")
        user = _gql({
            "organization": None,
            "user": {"projectsV2": {
                "nodes": [{"id": "P3", "title": "Personal", "number": 7}],
                "pageInfo": {"hasNextPage": False, "endCursor": None}}},
        }, errors=[{"message": "Could not resolve to an Organization"}])
        with patch.object(client, "_request", return_value=user):
            assert [p["id"] for p in client.get_owner_projects_v2(
                "ownerhandle")] == ["P3"]
        none = _gql({"organization": None, "user": None})
        with patch.object(client, "_request", return_value=none):
            assert client.get_owner_projects_v2("nobody") == []
        bad_cursor = _gql({
            "organization": {"projectsV2": {
                "nodes": [], "pageInfo": {"hasNextPage": True,
                                          "endCursor": None}}},
            "user": None,
        })
        with patch.object(client, "_request", return_value=bad_cursor):
            assert client.get_owner_projects_v2("acme") is None
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.get_owner_projects_v2("acme") is None


class _OwnerBoardClient:
    def __init__(self):
        self.owner_calls = []
        self.items_calls = []

    def get_repo_projects_v2(self, owner, repo):
        return []  # no project linked to any repo

    def get_owner_projects_v2(self, owner):
        self.owner_calls.append(owner)
        return [{"id": "P9", "title": "Org Roadmap", "number": 3}]

    def get_project_items(self, project_id, after=None):
        self.items_calls.append(project_id)
        return ([{
            "item_id": "org-item-1", "content_type": "Issue",
            "content_number": 5, "content_repo": "acme/widget",
            "title": "Issue 5", "status": "Todo",
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Todo"}],
        }], None, False)


class TestOwnerBoardsHarvester:
    def test_owner_project_discovered_once_across_owner_repos(self, store,
                                                              tmp_path):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        client = _OwnerBoardClient()
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config",
                          return_value=HubConfig(github_board_fields=True)):
            h._poll_projects(1, "acme", "widget")
            h._poll_projects(rid2, "acme", "libs")
        assert client.owner_calls == ["acme"]  # cached for the poll cycle
        assert client.items_calls == ["P9"]    # cards read for its home copy
        projects = store.list_projects(1)
        assert [p["project_id"] for p in projects] == ["P9"]
        assert store.list_projects(rid2) == []
        cards = store.list_project_items(1)
        assert [c["item_id"] for c in cards] == ["org-item-1"]
        assert cards[0]["content_repo"] == "acme/widget"
        assert store.find_project_by_owner_number("acme", 3)["repo_id"] == 1
        from hub.mcp_server import _get_github_projects
        res = _get_github_projects(str(store.db_path), owner="acme",
                                   hide=False)
        assert [p["project_id"] for p in res["projects"]] == ["P9"]
        assert [c["item_id"] for c in res["cards"]] == ["org-item-1"]

    def test_owner_project_with_linked_duplicate_is_not_read_twice(self, store):
        client = _OwnerBoardClient()
        client.get_repo_projects_v2 = lambda owner, repo: [
            {"id": "P9", "title": "Org Roadmap", "number": 3}]
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config",
                          return_value=HubConfig(github_board_fields=True)):
            h._poll_projects(1, "acme", "widget")
        assert client.items_calls == ["P9"]
        assert [p["project_id"] for p in store.list_projects(1)] == ["P9"]


# ── Point 3: content_repo, unique cards, cross-repo cards ──────────────────

class TestActivityContentRepoAndDedupe:
    def _seed(self, db):
        store = GitStore(db_path=db)
        rid1 = store.register_repo(_repo_cfg())
        rid1b = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                              "acme", "libs"))
        for rid, gid, owner, name in ((rid1, 1001, "acme", "widget"),
                                      (rid1b, 1002, "acme", "libs")):
            store.set_github_identity(rid, gid, owner, name)
            store.mark_github_sync(rid)
            store.upsert_projects(rid, [{
                "id": "P1", "owner": "acme", "number": 4,
                "title": "Roadmap"}])
        store.upsert_issues(rid1, [_issue(1)])
        store.upsert_project_items(rid1, [
            {"item_id": "shared", "project_id": "P1",
             "project_title": "Roadmap", "content_type": "Issue",
             "content_number": 1, "content_repo": "acme/widget",
             "title": "Issue 1", "status": "Todo", "fields": []},
            {"item_id": "cross", "project_id": "P1",
             "project_title": "Roadmap", "content_type": "Issue",
             "content_number": 2, "content_repo": "globex/other",
             "title": "Cross repo card", "status": "Doing",
             "fields": [{"name": "Status", "type": "single_select",
                         "value": "Doing"}]},
        ])
        store.upsert_project_items(rid1b, [
            {"item_id": "shared", "project_id": "P1",
             "project_title": "Roadmap", "content_type": "Issue",
             "content_number": 1, "content_repo": "acme/widget",
             "title": "Issue 1", "status": "Todo", "fields": []},
        ])
        store.close()
        return db

    def test_cards_unique_document_wide_and_cross_repo_kept(self, tmp_path):
        db = self._seed(tmp_path / "github.db")
        doc = build_activity(db, "2026-11-02", "2026-11-03",
                             tz=timezone.utc, config=HubConfig(timezone="UTC"))
        cards = [(r["repo"]["label"], c["project_id"], c["item_id"],
                  c["content_repo"]) for r in doc["repos"]
                 for c in r["board"]]
        assert sorted(cards) == [
            ("acme/widget", "P1", "cross", "globex/other"),
            ("acme/widget", "P1", "shared", "acme/widget"),
        ]
        assert len([c for c in cards if c[2] == "shared"]) == 1
        # The cross-repo card (number 2 not an issue of acme/widget) is kept.
        by_id = {c[2]: c for c in cards}
        assert by_id["cross"][3] == "globex/other"

    def test_activity_accepts_prefix_11_database_without_migrating(
            self, tmp_path):
        db = tmp_path / "pre12.db"
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.executescript(_PR_STATS_SCHEMA)
        conn.executescript(_COORDINATION_SCHEMA)
        conn.executescript(_HIERARCHY_SYNC_SCHEMA)
        conn.execute("ALTER TABLE github_project_items ADD COLUMN project_id TEXT")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN status TEXT"
                     " NOT NULL DEFAULT 'synced'")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN gone_reason TEXT")
        conn.execute("ALTER TABLE github_issue_event_sync ADD COLUMN gone_at TEXT")
        conn.execute("ALTER TABLE github_issue_hierarchy_sync ADD COLUMN reason TEXT")
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
                     " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 12):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at,"
            " last_github_sync_at, kind, github_id) VALUES"
            " ('/Users/u/work/acme/widget', 'github.com/acme/widget', 'acme',"
            " 'widget', '2026-10-01T10:00:00', '2026-12-31T00:00:00+00:00',"
            " 'code', 1001)")
        conn.execute(
            "INSERT INTO github_projects (repo_id, project_id, owner, number,"
            " title, synced_at) VALUES (1, 'P1', 'acme', 4, 'Roadmap',"
            " '2026-11-01')")
        conn.execute(
            "INSERT INTO github_issues (repo_id, number, title, state, author,"
            " assignees, labels, created_at, updated_at, is_pull_request)"
            " VALUES (1, 5, 'Issue 5', 'open', 'alice', '[]', '[]',"
            " '2026-11-02T12:00:00', '2026-11-02T13:00:00', 0)")
        conn.execute(
            "INSERT INTO github_project_items (repo_id, item_id, project_title,"
            " content_type, content_number, title, status, updated_at,"
            " project_id) VALUES (1, 'item-5', 'Roadmap', 'Issue', 5,"
            " 'Issue 5', 'Todo', '2026-11-02T13:00:00', 'P1')")
        conn.execute(
            "INSERT INTO github_issue_events (repo_id, item_number, event_id,"
            " event_type, field, old_value, new_value, actor, occurred_at,"
            " fetched_at) VALUES (1, 5, 'e1', 'closed', '', 'open', 'closed',"
            " 'alice', '2026-11-02T13:00:00', '2026-11-02T13:01:00')")
        conn.commit()
        conn.close()
        doc = build_activity(db, "2026-11-02", "2026-11-03",
                             tz=timezone.utc, config=HubConfig(timezone="UTC"))
        repo = doc["repos"][0]
        assert [c["item_id"] for c in repo["board"]] == ["item-5"]
        assert repo["board"][0]["content_repo"] == ""
        assert repo["events"][0]["project_id"] == ""
        assert repo["events"][0]["source"] == "timeline"
        # Read-only export did not migrate the database.
        check = sqlite3.connect(db)
        cols = {r[1] for r in check.execute(
            "PRAGMA table_info(github_project_items)")}
        versions = [r[0] for r in check.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        check.close()
        assert "content_repo" not in cols and versions == list(range(1, 12))
        from hub.mcp_server import _get_github_issue_events
        old_events = _get_github_issue_events(str(db), tz=timezone.utc,
                                              hide=False)
        assert old_events["events"][0]["project_id"] == ""
        assert old_events["events"][0]["source"] == "timeline"

        # Opening the store applies migration 12 additively and idempotently.
        GitStore(db).close()
        GitStore(db).close()
        check = sqlite3.connect(db)
        item_cols = {r[1] for r in check.execute(
            "PRAGMA table_info(github_project_items)")}
        event_cols = {r[1] for r in check.execute(
            "PRAGMA table_info(github_issue_events)")}
        sync_cols = {r[1] for r in check.execute(
            "PRAGMA table_info(github_issue_event_sync)")}
        versions = [r[0] for r in check.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        row = check.execute(
            "SELECT item_id, project_id, content_repo FROM github_project_items"
        ).fetchone()
        event = check.execute(
            "SELECT event_id, project_id, source FROM github_issue_events"
        ).fetchone()
        check.close()
        assert {"content_repo"} <= item_cols
        assert {"project_id", "source"} <= event_cols
        assert "status_fetched_at" in sync_cols
        assert versions == list(range(1, 15))
        assert row == ("item-5", "P1", "")
        assert event == ("e1", "", "timeline")

    def test_mcp_projects_and_activity_mask_content_repo(self, tmp_path):
        from hub.mcp_server import _get_activity, _get_github_projects
        db = self._seed(tmp_path / "github.db")
        res = _get_github_projects(str(db), hide=True)
        blob = json.dumps(res).lower()
        assert "acme" not in blob and "globex" not in blob
        assert res["cards"][0]["content_repo"].startswith("hidden:")
        doc = _get_activity(str(db), "2026-11-02", "2026-11-03",
                            tz=timezone.utc, hide=True)
        blob = json.dumps(doc).lower()
        assert "acme" not in blob and "globex" not in blob
        repos = [r for repo in doc["repos"] for r in [repo]]
        assert any(c["content_repo"].startswith("hidden:")
                   for repo in repos for c in repo["board"])


# ── Point 4: reference origin filter ───────────────────────────────────────

@pytest.fixture
def refs_db(tmp_path):
    db = tmp_path / ".moolmesh" / "github.db"
    db.parent.mkdir()
    store = GitStore(db_path=db)
    rid = store.register_repo(_repo_cfg())
    store.set_github_identity(rid, 1001, "acme", "widget")
    store.mark_github_sync(rid)
    store.upsert_issues(rid, [_issue(1, updated="2026-11-02T12:00:00Z")])
    store.replace_references(rid, 1, "title", "", [
        {"ref_type": "issue", "target_repo": "acme/widget", "target_number": 2}])
    store.replace_references(rid, 1, "body", "", [
        {"ref_type": "cross_repo", "target_repo": "globex/libs",
         "target_number": 3}])
    store.replace_references(rid, 1, "comment", "c1", [
        {"ref_type": "issue", "target_repo": "acme/widget",
         "target_number": 4}])
    store.replace_references(rid, 1, "api", "", [
        {"ref_type": "sub_issue", "target_repo": "acme/widget",
         "target_number": 5}])
    store.close()
    return db


class TestReferenceSources:
    def test_filter_optional_and_default_all(self, refs_db):
        def refs(**kw):
            doc = build_activity(refs_db, "2026-11-02", "2026-11-03",
                                 tz=timezone.utc,
                                 config=HubConfig(timezone="UTC"), **kw)
            return {(r["source_field"], r["source_id"])
                    for r in doc["repos"][0]["references"]}
        assert refs() == {("title", ""), ("body", ""), ("comment", "c1"),
                          ("api", "")}
        assert refs(reference_sources=None) == refs()
        assert refs(reference_sources="") == refs()
        assert refs(reference_sources="body,comment") == {
            ("body", ""), ("comment", "c1")}
        assert refs(reference_sources=["title", "api"]) == {
            ("title", ""), ("api", "")}
        with pytest.raises(ActivityError) as e:
            refs(reference_sources="body,slack")
        assert e.value.reason == "bad_args" and e.value.exit_code == 2

    def test_cli_and_mcp_reference_sources(self, refs_db, capsys):
        from hub import cli
        from hub.mcp_server import _get_activity
        args = argparse.Namespace(
            since="2026-11-02", until="2026-11-03", repo=[], output=None,
            allow_incomplete=False, format="json",
            reference_sources="comment")
        with patch("pathlib.Path.home", lambda: refs_db.parent.parent), \
                patch("hub.config.load_config",
                      lambda: HubConfig(timezone="UTC")):
            assert cli.cmd_activity_export(args) == 0
        out = json.loads(capsys.readouterr().out)
        fields = {r["source_field"]
                  for r in out["repos"][0]["references"]}
        assert fields == {"comment"}
        args.reference_sources = "bogus"
        with patch("pathlib.Path.home", lambda: refs_db.parent.parent), \
                patch("hub.config.load_config",
                      lambda: HubConfig(timezone="UTC")):
            assert cli.cmd_activity_export(args) == 2
        assert "reference sources" in capsys.readouterr().err

        mcp = _get_activity(str(refs_db), "2026-11-02", "2026-11-03",
                            tz=timezone.utc, hide=False,
                            reference_sources=["body"])
        assert {r["source_field"]
                for r in mcp["repos"][0]["references"]} == {"body"}
        bad = _get_activity(str(refs_db), "2026-11-02", "2026-11-03",
                            tz=timezone.utc, hide=False,
                            reference_sources="bogus")
        assert bad["repos"] == [] and bad["reason"] == "bad_args"

    def test_help_lists_reference_sources(self, capsys):
        from hub import cli
        with patch("sys.argv", ["mool", "activity", "export", "--help"]), \
                pytest.raises(SystemExit):
            cli.main()
        out = capsys.readouterr().out
        assert "--reference-sources" in out
        assert "body, comment, api" in out
