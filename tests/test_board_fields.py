"""Full Projects v2 boards (E19 change 1) — synthetic fixtures, no network."""
from __future__ import annotations

import json
import sqlite3
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore, _SCHEMA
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


def _graphql_response(data, errors=None):
    body = {"data": data}
    if errors:
        body["errors"] = errors
    return 200, {}, json.dumps(body).encode()


class TestClientProjects:
    def test_projects_v2_paginates(self):
        client = GitHubClient("t")
        pages = [
            _graphql_response({"repository": {"projectsV2": {
                "nodes": [{"id": "p1", "title": "One", "number": 1}],
                "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
            }}}),
            _graphql_response({"repository": {"projectsV2": {
                "nodes": [{"id": "p2", "title": "Two", "number": 2}],
                "pageInfo": {"hasNextPage": False, "endCursor": "c2"},
            }}}),
        ]
        with patch.object(client, "_request", side_effect=pages) as req:
            projects = client.get_repo_projects_v2("acme", "widget")
        assert [p["id"] for p in projects] == ["p1", "p2"]
        assert req.call_count == 2
        first = json.loads(req.call_args_list[0].kwargs["body"])
        second = json.loads(req.call_args_list[1].kwargs["body"])
        assert "projectsV2(first: 100" in first["query"]
        assert "after" not in first["variables"]
        assert second["variables"]["after"] == "c1"

    def test_project_items_all_field_types_and_field_values_pagination(self):
        client = GitHubClient("t")
        first = _graphql_response({"node": {"items": {
            "nodes": [{
                "id": "item-1",
                "fieldValues": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "fv1"},
                    "nodes": [
                        {"__typename": "ProjectV2ItemFieldSingleSelectValue",
                         "name": "In Progress",
                         "field": {"name": "Status"}},
                        {"__typename": "ProjectV2ItemFieldDateValue",
                         "date": "2026-10-31", "field": {"name": "Due"}},
                    ],
                },
                "content": {"title": "Card 1", "number": 12, "state": "OPEN",
                            "assignees": {"nodes": []}},
            }],
            "pageInfo": {"hasNextPage": True, "endCursor": "it1"},
        }}})
        second = _graphql_response({"node": {"fieldValues": {
            "pageInfo": {"hasNextPage": False, "endCursor": "fv2"},
            "nodes": [
                {"__typename": "ProjectV2ItemFieldNumberValue",
                 "number": 3, "field": {"name": "Estimate"}},
                {"__typename": "ProjectV2ItemFieldTextValue",
                 "text": "a note", "field": {"name": "Notes"}},
                {"__typename": "ProjectV2ItemFieldIterationValue",
                 "title": "Sprint 4", "startDate": "2026-10-20",
                 "duration": 14, "iterationId": "it1",
                 "field": {"name": "Sprint"}},
            ],
        }}})
        with patch.object(client, "_request",
                          side_effect=[first, second]) as req:
            items, cursor, has_next = client.get_project_items(
                "project-1", after="page-0")

        assert len(items) == 1 and cursor == "it1" and has_next is True
        item = items[0]
        assert item["status"] == "In Progress"
        assert item["content_number"] == 12 and item["content_type"] == "Issue"
        by_name = {f["name"]: f for f in item["fields"]}
        assert by_name["Status"]["type"] == "single_select"
        assert by_name["Status"]["value"] == "In Progress"
        assert by_name["Due"]["type"] == "date"
        assert by_name["Due"]["value"] == "2026-10-31"
        assert by_name["Estimate"] == {"name": "Estimate", "type": "number",
                                       "value": 3}
        assert by_name["Notes"]["type"] == "text"
        assert by_name["Notes"]["value"] == "a note"
        assert by_name["Sprint"]["type"] == "iteration"
        assert by_name["Sprint"]["value"] == "Sprint 4"
        assert by_name["Sprint"]["start_date"] == "2026-10-20"
        assert by_name["Sprint"]["duration"] == 14
        # Both queries request 100 field values and the first asks all types.
        q1 = json.loads(req.call_args_list[0].kwargs["body"])["query"]
        q2 = json.loads(req.call_args_list[1].kwargs["body"])
        assert "fieldValues(first: 100" in q1
        assert "ProjectV2ItemFieldDateValue" in q1
        assert "ProjectV2ItemFieldIterationValue" in q1
        assert q2["variables"] == {"itemId": "item-1", "after": "fv1"}

    def test_project_by_owner_number_organization(self):
        client = GitHubClient("t")
        resp = _graphql_response({
            "organization": {"projectV2": {"id": "P_1", "title": "Roadmap",
                                           "number": 4}},
            "user": None,
        }, errors=[{"message": "Could not resolve to a User"}])
        with patch.object(client, "_request", return_value=resp) as req:
            project = client.get_project_by_owner_number("acme", 4)
        assert project == {"id": "P_1", "title": "Roadmap", "number": 4}
        sent = json.loads(req.call_args.kwargs["body"])
        assert "organization(login: $login)" in sent["query"]
        assert "user(login: $login)" in sent["query"]
        assert sent["variables"] == {"login": "acme", "number": 4}

    def test_project_by_owner_number_user_and_missing(self):
        client = GitHubClient("t")
        resp = _graphql_response({
            "organization": None,
            "user": {"projectV2": {"id": "P_2", "title": "Personal",
                                   "number": 7}},
        })
        with patch.object(client, "_request", return_value=resp):
            assert client.get_project_by_owner_number("ownerhandle", 7)["id"] == "P_2"
        with patch.object(client, "_request",
                          return_value=_graphql_response(
                              {"organization": {"projectV2": None},
                               "user": {"projectV2": None}})):
            assert client.get_project_by_owner_number("acme", 99) is None
        with patch.object(client, "_request", return_value=(404, {}, b"")):
            assert client.get_project_by_owner_number("acme", 4) is None


class TestStoreFields:
    def test_fields_are_stored_with_types_and_dates(self, store):
        items = [{
            "item_id": "item-1", "project_id": "P1",
            "project_title": "Board", "content_type": "Issue",
            "content_number": 12, "title": "Card 1", "status": "In Progress",
            "fields": [
                {"name": "Status", "type": "single_select",
                 "value": "In Progress"},
                {"name": "Due", "type": "date", "value": "2026-10-31",
                 "date": "2026-10-31"},
                {"name": "Estimate", "type": "number", "value": 3.5},
                {"name": "Notes", "type": "text", "value": "hello"},
                {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
                 "iteration_id": "it1", "start_date": "2026-10-20",
                 "duration": 14},
            ],
        }]
        store.upsert_project_items(1, items)
        out = store.list_project_items(1)
        assert len(out) == 1
        fields = {f["name"]: f for f in out[0]["fields"]}
        assert fields["Status"]["value"] == "In Progress"
        assert fields["Due"]["date"] == "2026-10-31"
        assert fields["Estimate"]["number"] == 3.5
        assert fields["Notes"]["value"] == "hello"
        assert fields["Sprint"]["detail"] == {
            "iteration_id": "it1", "start_date": "2026-10-20", "duration": 14}
        row = store._get_conn().execute(
            "SELECT date_value, field_type FROM github_project_item_fields"
            " WHERE item_id = 'item-1' AND field_name = 'Due'").fetchone()
        assert row == ("2026-10-31", "date")
        # Existing board read keeps its shape.
        board = store.get_project_board(1)
        assert board["In Progress"][0]["item_id"] == "item-1"

    def test_prune_removes_cards_but_keeps_history(self, store):
        store.upsert_project_items(1, [
            {"item_id": "a", "project_id": "P1", "title": "A",
             "status": "Todo", "fields": [
                 {"name": "Due", "type": "date", "value": "2026-10-01"}]},
            {"item_id": "b", "project_id": "P1", "title": "B",
             "status": "Done"},
        ])
        store.upsert_issue_events(1, 12, [{
            "event_id": "e1", "event_type": "status_changed",
            "field": "Status", "old_value": "Todo", "new_value": "Done",
            "actor": "ownerhandle", "occurred_at": "2026-10-02T10:00:00Z",
        }])
        store.upsert_project_items(1, [
            {"item_id": "a", "project_id": "P1", "title": "A",
             "status": "Done", "fields": []},
        ], prune=True, project_ids=["P1"])
        assert [i["item_id"] for i in store.list_project_items(1)] == ["a"]
        assert store._get_conn().execute(
            "SELECT COUNT(*) FROM github_project_item_fields"
            " WHERE item_id = 'b'").fetchone()[0] == 0
        assert len(store.get_issue_events(1, 12)) == 1
        # An empty board read removes every card of that project.
        store.upsert_project_items(1, [], prune=True, project_ids=["P1"])
        assert store.list_project_items(1) == []

    def test_find_project_by_owner_number(self, store):
        store.upsert_projects(1, [
            {"id": "P1", "title": "Roadmap", "number": 4, "owner": "Acme"},
            {"id": "P2", "title": "Other", "number": 9, "owner": "acme"},
        ])
        found = store.find_project_by_owner_number("acme", 4)
        assert found["project_id"] == "P1" and found["title"] == "Roadmap"
        assert store.find_project_by_owner_number("acme", 99) is None
        assert [p["number"] for p in store.list_projects(1)] == [4, 9]


class _ProjectClient:
    def __init__(self, items):
        self.items = items

    def get_repo_projects_v2(self, owner, repo):
        return [{"id": "P1", "title": "Board", "number": 4}]

    def get_project_items(self, project_id, after=None):
        return [dict(i, item_id=i["item_id"]) for i in self.items], None, False


class TestProjectReadFailure:
    def test_client_returns_none_on_failure(self):
        client = GitHubClient("t")
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.get_project_items("project-1") == (None, None, False)
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.get_project_item_field_values("item-1") == (None, None, False)

    def test_failed_read_keeps_existing_cards(self, store):
        store.upsert_project_items(1, [
            {"item_id": "a", "project_id": "P1", "title": "A",
             "status": "Todo", "fields": []},
        ])

        class FailingClient:
            def get_repo_projects_v2(self, owner, repo):
                return [{"id": "P1", "title": "Board", "number": 4}]

            def get_project_items(self, project_id, after=None):
                return None, None, False

        GitHubHarvester(store, FailingClient())._poll_projects(
            1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["a"]

    def test_partial_field_values_read_keeps_existing_cards(self, store):
        store.upsert_project_items(1, [
            {"item_id": "a", "project_id": "P1", "title": "A",
             "status": "Todo", "fields": []},
        ])
        client = GitHubClient("t")
        first = _graphql_response({"node": {"items": {
            "nodes": [{
                "id": "a",
                "fieldValues": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "fv1"},
                    "nodes": [],
                },
                "content": {"title": "A", "number": 1, "state": "OPEN",
                            "assignees": {"nodes": []}},
            }],
            "pageInfo": {"hasNextPage": False, "endCursor": "it1"},
        }}})

        class PartialClient:
            def get_repo_projects_v2(self, owner, repo):
                return [{"id": "P1", "title": "Board", "number": 4}]

            def get_project_items(self, project_id, after=None):
                return client.get_project_items(project_id, after=after)

        with patch.object(client, "_request",
                          side_effect=[first, (500, {}, b"")]):
            items, _, _ = client.get_project_items("P1")
        assert items is None
        GitHubHarvester(store, PartialClient())._poll_projects(
            1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["a"]


class TestHarvesterProjects:
    def test_poll_prunes_removed_cards_and_sets_project_id(self, store):
        client = _ProjectClient([
            {"item_id": "a", "content_type": "Issue", "content_number": 1,
             "title": "A", "status": "Todo",
             "fields": [{"name": "Due", "type": "date", "value": "2026-10-01"}]},
            {"item_id": "b", "content_type": "Issue", "content_number": 2,
             "title": "B", "status": "Done", "fields": []},
        ])
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_board_fields=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_projects(1, "acme", "widget")
            items = store.list_project_items(1)
            assert {i["item_id"] for i in items} == {"a", "b"}
            assert all(i["project_id"] == "P1" for i in items)
            assert store.find_project_by_owner_number("acme", 4)["project_id"] == "P1"
            # A card taken off the board vanishes on the next read.
            client.items = [client.items[0]]
            h._poll_projects(1, "acme", "widget")
        assert [i["item_id"] for i in store.list_project_items(1)] == ["a"]
        assert store.get_project_board(1)["Todo"][0]["item_id"] == "a"


class TestMigration9:
    def test_previous_db_gains_fields_without_touching_rows(self, tmp_path):
        db = tmp_path / "github.db"
        conn = sqlite3.connect(db)
        conn.executescript(_SCHEMA)
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
                     " name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for v in range(1, 9):
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                         (v, f"m{v}", "2026-10-01"))
        conn.execute(
            "INSERT INTO repos (path, remote_url, owner, repo_name, added_at)"
            " VALUES ('/Users/u/work/acme/widget', 'github.com/acme/widget',"
            " 'acme', 'widget', '2026-10-01T10:00:00')")
        conn.execute(
            "INSERT INTO github_issues (repo_id, number, title, state,"
            " created_at, updated_at) VALUES (1, 5, 'Issue 5', 'open',"
            " '2026-10-01T00:00:00', '2026-10-02T00:00:00')")
        conn.execute(
            "INSERT INTO github_project_items (repo_id, item_id, project_title,"
            " content_type, content_number, title, status, updated_at)"
            " VALUES (1, 'item-1', 'Board', 'Issue', 5, 'Issue 5', 'Todo',"
            " '2026-10-02T00:00:00')")
        conn.commit()
        before_issues = conn.execute("SELECT * FROM github_issues").fetchall()
        before_items = conn.execute(
            "SELECT item_id, project_title, status FROM github_project_items"
        ).fetchall()
        conn.close()

        for _ in range(2):
            s = GitStore(db)
            s.close()

        conn = sqlite3.connect(db)
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        cols = {r[1] for r in conn.execute("PRAGMA table_info(github_project_items)")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        after_issues = conn.execute("SELECT * FROM github_issues").fetchall()
        after_items = conn.execute(
            "SELECT item_id, project_title, status FROM github_project_items"
        ).fetchall()
        conn.close()
        assert {"github_projects", "github_project_item_fields",
                "github_references", "github_issue_events",
                "github_issue_event_sync",
                "github_issue_hierarchy_sync"} <= tables
        assert "project_id" in cols
        assert versions == list(range(1, 15))
        assert after_issues == before_issues
        assert after_items == before_items
