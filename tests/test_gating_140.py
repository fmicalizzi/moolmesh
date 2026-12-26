"""Criterion B gating for 1.40 — extra-quota/disk features off by default.

Synthetic acme fixtures only; no network.
"""
from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig, load_config, save_config
from hub.harvesters.github_harvester import GitHubHarvester


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


def _issue(number=1, body="", updated="2026-10-20T12:00:00Z"):
    return {
        "number": number, "title": f"Issue {number}", "state": "open",
        "user": {"login": "ownerhandle"}, "assignees": [], "labels": [],
        "created_at": "2026-10-19T12:00:00Z", "updated_at": updated,
        "body": body,
    }


def _milestone():
    return {"number": 1, "title": "v1", "state": "open", "due_on": None,
            "open_issues": 1, "closed_issues": 0,
            "updated_at": "2026-10-20T12:00:00Z"}


class _CountingClient:
    """Records every API-level call the harvester makes."""

    def __init__(self, *, comments=None, timeline=None):
        self.calls: list[str] = []
        self.comments = comments or []
        self.timeline = timeline or []
        self.project_items_lite = [{
            "item_id": "item-1", "content_type": "Issue",
            "content_number": 1, "title": "Issue 1", "status": "Todo",
            "assignees": [],
        }]
        self.project_items_full = [{
            "item_id": "item-1", "content_type": "Issue",
            "content_number": 1, "content_repo": "acme/widget",
            "title": "Issue 1", "status": "Todo", "assignees": [],
            "fields": [{"name": "Status", "type": "single_select",
                        "value": "Todo"}],
        }]

    def _rec(self, name):
        self.calls.append(name)

    def list_issues(self, owner, repo, state="all", etag=None):
        self._rec("list_issues")
        return 200, [_issue(1, body="closes #42")], "e1"

    def list_milestones(self, owner, repo, etag=None):
        self._rec("list_milestones")
        return 200, [_milestone()], "m1"

    def get_repo_projects_v2(self, owner, repo):
        self._rec("get_repo_projects_v2")
        return [{"id": "P1", "title": "Board", "number": 4}]

    def get_owner_projects_v2(self, owner):
        self._rec("get_owner_projects_v2")
        return []

    def get_projects_updated_at(self, project_ids, owner=None):
        self._rec("get_projects_updated_at")
        return {pid: "2026-10-20T12:00:00Z" for pid in project_ids}

    def get_project_items_lite(self, project_id, after=None):
        self._rec("get_project_items_lite")
        return list(self.project_items_lite), None, False

    def get_project_items(self, project_id, after=None):
        self._rec("get_project_items")
        return list(self.project_items_full), None, False

    def list_issue_comments(self, owner, repo, etag=None):
        self._rec("list_issue_comments")
        return 200, list(self.comments), "c1"

    def get_issue_hierarchy(self, owner, repo, numbers):
        self._rec("get_issue_hierarchy")
        return {int(n): {"parent": None, "sub_issues": [],
                         "sub_issues_total": 0} for n in numbers}

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        self._rec("list_issue_timeline")
        return 200, list(self.timeline)

    def get_issue_status_history(self, owner, repo, number):
        self._rec("get_issue_status_history")
        return None

    def graphql_blocked_seconds(self, owner=None):
        return 0.0

    def graphql_last_error(self, owner=None):
        return ""


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()


def _count(store, table):
    conn = sqlite3.connect(str(store.db_path))
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


class TestOptionsDefaults:
    def test_new_options_default_off_and_roundtrip(self, tmp_path, monkeypatch):
        import hub.config as config_module
        monkeypatch.setattr(config_module, "CONFIG_PATH",
                            tmp_path / "config.toml")
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        defaults = HubConfig()
        assert defaults.github_board_fields is False
        assert defaults.github_status_history is False
        assert defaults.github_references is False
        assert defaults.github_remote_commits is False
        save_config(defaults)
        text = (tmp_path / "config.toml").read_text(encoding="utf-8")
        for key in ("board_fields", "status_history", "references",
                    "remote_commits"):
            assert key not in text
        cfg = HubConfig(github_board_fields=True, github_status_history=True,
                        github_references=True)
        save_config(cfg)
        text = (tmp_path / "config.toml").read_text(encoding="utf-8")
        assert "board_fields = true" in text
        assert "status_history = true" in text
        assert "references = true" in text
        loaded = load_config()
        assert loaded.github_board_fields is True
        assert loaded.github_status_history is True
        assert loaded.github_references is True

    def test_invalid_option_values_fall_back_to_false(self, tmp_path):
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text(
            '[github]\nboard_fields = "yes"\n'
            'status_history = 1\nreferences = "true"\n', encoding="utf-8")
        with patch("hub.config.CONFIG_PATH", cfg_file):
            cfg = load_config()
        assert cfg.github_board_fields is False
        assert cfg.github_status_history is False
        assert cfg.github_references is False


class TestDefaultCycleRequests:
    @staticmethod
    def _cycle_1391(client, owner="acme", repo="widget"):
        """The requests one cycle made in 1.39.1 (main): issues, milestones,
        repo-linked projects list and the lite cards read."""
        client.list_issues(owner, repo, state="all", etag=None)
        client.list_milestones(owner, repo, etag=None)
        projects = client.get_repo_projects_v2(owner, repo)
        for project in projects:
            cursor = None
            while True:
                _items, next_cursor, has_next = client.get_project_items(
                    project["id"], after=cursor)
                if not has_next:
                    break
                cursor = next_cursor

    def test_140_default_cycle_asks_same_or_less_than_1391(self, store):
        base = _CountingClient()
        self._cycle_1391(base)
        client = _CountingClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            h._poll_projects(1, "acme", "widget")
        assert len(client.calls) <= len(base.calls)
        assert len(base.calls) == 4
        assert client.calls == ["list_issues", "list_milestones",
                                "get_repo_projects_v2",
                                "get_project_items_lite"]
        # Steady cycle: cached repo list -> strictly fewer requests.
        first = len(client.calls)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            h._poll_projects(1, "acme", "widget")
        second = client.calls[first:]
        assert len(second) <= len(base.calls)
        assert len(second) < len(client.calls[:first])
        for extra in ("list_issue_comments", "get_issue_hierarchy",
                      "list_issue_timeline", "get_issue_status_history",
                      "get_owner_projects_v2", "get_projects_updated_at",
                      "get_project_items"):
            assert extra not in client.calls


class TestDefaultOffBehaviour:
    def test_issues_poll_default_makes_no_extra_requests_or_rows(self, store):
        client = _CountingClient(
            comments=[{"id": 9, "body": "see #7",
                       "issue_url": "https://api.github.com/repos/acme/widget/issues/1"}],
            timeline=[{"id": 1, "event": "closed",
                       "actor": {"login": "ownerhandle"},
                       "created_at": "2026-10-20T10:00:00Z"}])
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config", return_value=HubConfig()):
            h._poll_issues_prs(1, "acme", "widget")
        assert client.calls == ["list_issues"]
        for table in ("github_references", "github_issue_events",
                      "github_issue_event_sync", "github_issue_hierarchy_sync"):
            assert _count(store, table) == 0

    def test_references_flag_enables_refs_comments_and_hierarchy(self, store):
        client = _CountingClient(
            comments=[{"id": 9, "body": "see #7",
                       "issue_url": "https://api.github.com/repos/acme/widget/issues/1"}])
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_references=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
        for expected in ("list_issue_comments", "get_issue_hierarchy"):
            assert expected in client.calls
        assert _count(store, "github_references") > 0
        assert _count(store, "github_issue_hierarchy_sync") > 0
        assert "list_issue_timeline" not in client.calls

    def test_status_history_flag_enables_timeline_only(self, store):
        client = _CountingClient(
            timeline=[{"id": 1, "event": "closed",
                       "actor": {"login": "ownerhandle"},
                       "created_at": "2026-10-20T10:00:00Z"}])
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_status_history=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
        assert "list_issue_timeline" in client.calls
        assert "list_issue_comments" not in client.calls
        assert "get_issue_hierarchy" not in client.calls
        assert _count(store, "github_issue_events") == 1

    def test_projects_default_is_lite_repo_linked_only(self, store):
        client = _CountingClient()
        h = GitHubHarvester(store, client)
        with patch.object(h, "_get_cached_config", return_value=HubConfig()):
            h._poll_projects(1, "acme", "widget")
        assert client.calls == ["get_repo_projects_v2",
                                "get_project_items_lite"]
        items = store.list_project_items(1)
        assert [i["item_id"] for i in items] == ["item-1"]
        assert items[0]["fields"] == []
        assert (items[0].get("content_repo") or "") == ""
        assert _count(store, "github_project_item_fields") == 0
        # No lite fields -> no diff events either.
        assert _count(store, "github_issue_events") == 0

    def test_projects_board_fields_enables_full_read_and_owner_boards(self,
                                                                     store):
        client = _CountingClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(github_board_fields=True)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_projects(1, "acme", "widget")
        assert "get_owner_projects_v2" in client.calls
        assert "get_project_items" in client.calls
        assert "get_project_items_lite" not in client.calls
        items = store.list_project_items(1)
        assert items[0]["fields"][0]["name"] == "Status"
        assert _count(store, "github_project_item_fields") == 1


class TestRepoBackfillGating:
    class _BackfillClient:
        def __init__(self):
            self.calls = []

        def list_issues(self, owner, repo, state="all", max_pages=None):
            self.calls.append("list_issues")
            return 200, [_issue(1, body="closes #42")], None

        def list_issue_comments(self, owner, repo, max_pages=None):
            self.calls.append("list_issue_comments")
            return 200, [], None

        def get_issue_hierarchy(self, owner, repo, numbers):
            self.calls.append("get_issue_hierarchy")
            return {}

    def test_repo_sync_all_does_not_backfill_refs_by_default(self, store):
        from hub.cli import _sync_github_issues
        client = self._BackfillClient()
        with patch("hub.config.load_config", return_value=HubConfig()):
            items, status = _sync_github_issues(store, 1, _repo_cfg(), client)
        assert (items, status) == (1, 200)
        assert client.calls == ["list_issues"]
        assert _count(store, "github_references") == 0
        assert _count(store, "github_issue_hierarchy_sync") == 0

    def test_repo_sync_all_backfills_refs_when_enabled(self, store):
        from hub.cli import _sync_github_issues
        client = self._BackfillClient()
        with patch("hub.config.load_config",
                   return_value=HubConfig(github_references=True)):
            items, status = _sync_github_issues(store, 1, _repo_cfg(), client)
        assert (items, status) == (1, 200)
        assert "list_issue_comments" in client.calls
        assert "get_issue_hierarchy" in client.calls
        assert _count(store, "github_references") > 0
