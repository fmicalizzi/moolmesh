"""Criterion B gating for 1.40 — extra-quota/disk features off by default.

Synthetic acme fixtures only; no network.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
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
        assert len(client.calls) == len(base.calls) + 1
        assert client.calls == ["list_issues", "list_milestones",
                                "get_repo_projects_v2",
                                "get_projects_updated_at",
                                "get_project_items_lite"]
        # Steady cycle: cached repo list, the 1-point updatedAt check and
        # 0 card pages (fewer points than 1.40.0's lite page, same calls).
        first = len(client.calls)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_issues_prs(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            h._poll_projects(1, "acme", "widget")
        second = client.calls[first:]
        assert second == ["list_issues", "list_milestones",
                          "get_projects_updated_at"]
        assert len(second) <= 3
        assert "get_project_items_lite" not in second
        for extra in ("list_issue_comments", "get_issue_hierarchy",
                      "list_issue_timeline", "get_issue_status_history",
                      "get_owner_projects_v2", "get_projects_updated_at",
                      "get_project_items"):
            if extra == "get_projects_updated_at":
                assert extra in client.calls
                continue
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
                                "get_projects_updated_at",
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


class TestLiteUpdatedAtSkip:
    """The default lite read skips unchanged boards by updatedAt too."""

    class _Client(_CountingClient):
        def __init__(self, updated="2026-10-20T12:00:00Z", response="ok"):
            super().__init__()
            self.updated = updated
            self.response = response
            self.updated_fail = False
            self.lite_pages = 0

        def get_projects_updated_at(self, project_ids, owner=None):
            self._rec("get_projects_updated_at")
            if self.updated_fail:
                return None
            if self.response == "missing":
                return {}
            if self.response == "null":
                return {pid: None for pid in project_ids}
            return {pid: self.updated for pid in project_ids}

        def get_project_items_lite(self, project_id, after=None):
            self.lite_pages += 1
            return super().get_project_items_lite(project_id, after=after)

    @staticmethod
    def _cycle(h, cfg, owner="acme", repo="widget", repo_id=1):
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._poll_projects(repo_id, owner, repo)

    @staticmethod
    def _age_last_read(store, project_id, minutes):
        old = (datetime.now(timezone.utc)
               - timedelta(minutes=minutes)).isoformat()
        conn = sqlite3.connect(str(store.db_path))
        conn.execute("UPDATE github_projects SET last_read_ok_at = ?"
                     " WHERE project_id = ?", (old, project_id))
        conn.commit()
        conn.close()

    @staticmethod
    def _raw_project_updated_at(store, project_id):
        conn = sqlite3.connect(str(store.db_path))
        try:
            row = conn.execute(
                "SELECT project_updated_at FROM github_projects"
                " WHERE project_id = ?", (project_id,)).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def test_steady_cycle_costs_one_updated_at_check_and_no_pages(self,
                                                                   store):
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)  # baseline: one lite read
        assert client.lite_pages == 1
        link = store.get_project_links("P1")[0]
        assert link["project_updated_at"] == "2026-10-20T12:00:00Z"
        assert link["last_read_ok_at"]
        client.calls.clear()
        self._cycle(h, cfg)  # unchanged: only the batched updatedAt check
        assert client.calls == ["get_projects_updated_at"]
        assert client.lite_pages == 1
        assert [i["item_id"] for i in store.list_project_items(1)] == [
            "item-1"]
        assert _count(store, "github_project_item_fields") == 0
        assert _count(store, "github_issue_events") == 0

    def test_changed_updated_at_rereads_board(self, store):
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)
        client.updated = "2026-10-21T09:30:00Z"
        self._cycle(h, cfg)
        assert client.lite_pages == 2
        link = store.get_project_links("P1")[0]
        assert link["project_updated_at"] == "2026-10-21T09:30:00Z"

    def test_periodic_full_refresh_rereads_unchanged_board(self, store):
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)
        self._age_last_read(store, "P1", 31)
        self._cycle(h, cfg)
        assert client.lite_pages == 2

    def test_updated_at_check_failure_rereads_board(self, store):
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)
        client.updated_fail = True
        self._cycle(h, cfg)
        assert client.lite_pages == 2

    def test_null_updated_at_rereads_every_cycle_and_stores_no_baseline(
            self, store):
        client = self._Client(response="null")
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)
        client.calls.clear()
        self._cycle(h, cfg)
        assert client.calls == ["get_projects_updated_at",
                                "get_project_items_lite"]
        assert client.lite_pages == 2  # as in 1.40.0: read every cycle
        assert [i["item_id"] for i in store.list_project_items(1)] == [
            "item-1"]
        link = store.get_project_links("P1")[0]
        assert link["project_updated_at"] == ""
        assert link["last_read_ok_at"]
        assert self._raw_project_updated_at(store, "P1") is None
        assert _count(store, "github_project_item_fields") == 0
        assert _count(store, "github_issue_events") == 0

    def test_board_missing_from_nodes_response_rereads_every_cycle(
            self, store):
        client = self._Client(response="missing")
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)
        client.calls.clear()
        self._cycle(h, cfg)
        assert client.calls == ["get_projects_updated_at",
                                "get_project_items_lite"]
        assert client.lite_pages == 2  # missing from nodes(ids:) -> read
        assert [i["item_id"] for i in store.list_project_items(1)] == [
            "item-1"]
        link = store.get_project_links("P1")[0]
        assert link["project_updated_at"] == ""
        assert link["last_read_ok_at"]
        assert self._raw_project_updated_at(store, "P1") is None

    def test_lite_steady_cycle_asks_less_than_140_default(self, store):
        # 1.40.0 default steady projects cycle: cached repo list + one lite
        # card page (~2 points). This branch: cached repo list + updatedAt
        # check (~1 point) and no card page.
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        self._cycle(h, cfg)  # baseline
        client.calls.clear()
        pages = client.lite_pages
        self._cycle(h, cfg)
        assert client.lite_pages == pages  # 0 pages vs 1 in 1.40.0
        assert client.calls == ["get_projects_updated_at"]
        assert len(client.calls) <= 1  # <= 1.40.0's single lite call


class TestLiteMultiRepo:
    """Boards linked to several repos in the default lite read."""

    class _Client(_CountingClient):
        def __init__(self, updated="2026-10-20T12:00:00Z"):
            super().__init__()
            self.updated = updated
            self.lite_calls = []
            self.repo_projects = {
                "widget": [{"id": "P1", "title": "Board", "number": 4}],
                "libs": [{"id": "P1", "title": "Board", "number": 4}],
            }
            self.items = {
                "P1": [{
                    "item_id": "item-1", "content_type": "Issue",
                    "content_number": 1, "title": "Issue 1",
                    "status": "Todo", "assignees": [],
                }],
            }

        def get_repo_projects_v2(self, owner, repo):
            self._rec("get_repo_projects_v2")
            return [dict(p) for p in self.repo_projects.get(repo, [])]

        def get_projects_updated_at(self, project_ids, owner=None):
            self._rec("get_projects_updated_at")
            return {pid: self.updated for pid in project_ids}

        def get_project_items_lite(self, project_id, after=None):
            self._rec("get_project_items_lite")
            self.lite_calls.append(project_id)
            items = [dict(i) for i in self.items.get(project_id, [])]
            return items, None, False

    @staticmethod
    def _setup(store):
        return store.register_repo(
            _repo_cfg("/Users/u/work/acme/libs", "acme", "libs"))

    @staticmethod
    def _cfg():
        return HubConfig(repos=[
            _repo_cfg(),
            _repo_cfg("/Users/u/work/acme/libs", "acme", "libs"),
        ])

    @staticmethod
    def _cycle(h, cfg):
        with patch.object(h, "_get_cached_config", return_value=cfg):
            h._running = True
            h._poll_all_repos(h._poll_projects)

    def test_linked_board_read_once_per_cycle_without_over_dedupe(
            self, store):
        rid2 = self._setup(store)
        client = self._Client()
        client.repo_projects["widget"].append(
            {"id": "P2", "title": "Other", "number": 5})
        client.items["P2"] = [{
            "item_id": "item-2", "content_type": "Issue",
            "content_number": 2, "title": "Issue 2",
            "status": "Done", "assignees": [],
        }]
        h = GitHubHarvester(store, client)
        self._cycle(h, self._cfg())
        # P1 is linked to both repos and read once; P2 (one repo) once too.
        assert client.lite_calls == ["P1", "P2"]
        assert [i["item_id"] for i in store.list_project_items(1)] == [
            "item-1", "item-2"]
        assert [i["item_id"] for i in store.list_project_items(rid2)] == [
            "item-1"]
        links = store.get_project_links("P1")
        assert [l["repo_id"] for l in links] == [1, rid2]
        assert all(l["project_updated_at"] == "2026-10-20T12:00:00Z"
                   for l in links)
        assert all(l["last_read_ok_at"] for l in links)
        assert _count(store, "github_project_item_fields") == 0
        assert _count(store, "github_issue_events") == 0

    def test_unchanged_board_reads_no_pages_in_any_repo(self, store):
        self._setup(store)
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = self._cfg()
        self._cycle(h, cfg)
        assert client.lite_calls == ["P1"]
        client.calls.clear()
        self._cycle(h, cfg)
        assert client.calls == ["get_projects_updated_at"]
        assert client.lite_calls == ["P1"]

    def test_skipped_board_copies_cards_into_all_linked_repos(self, store):
        rid2 = self._setup(store)
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = self._cfg()
        self._cycle(h, cfg)
        conn = sqlite3.connect(str(store.db_path))
        conn.execute("DELETE FROM github_project_items WHERE repo_id = ?",
                     (rid2,))
        conn.commit()
        conn.close()
        assert store.list_project_items(rid2) == []
        client.calls.clear()
        self._cycle(h, cfg)  # skipped; _ensure_project_copies restores it
        assert client.calls == ["get_projects_updated_at"]
        assert client.lite_calls == ["P1"]  # no card page read
        copied = store.list_project_items(rid2)
        assert [c["item_id"] for c in copied] == ["item-1"]
        assert copied[0]["status"] == "Todo"
        assert copied[0]["project_id"] == "P1"

    def test_changed_updated_at_rereads_once_and_updates_all_repos(
            self, store):
        rid2 = self._setup(store)
        client = self._Client()
        h = GitHubHarvester(store, client)
        cfg = self._cfg()
        self._cycle(h, cfg)
        client.updated = "2026-10-21T09:30:00Z"
        client.items["P1"][0]["status"] = "Done"
        client.calls.clear()
        self._cycle(h, cfg)
        assert client.calls == ["get_projects_updated_at",
                                "get_project_items_lite"]
        assert client.lite_calls == ["P1", "P1"]
        for rid in (1, rid2):
            cards = store.list_project_items(rid)
            assert [c["item_id"] for c in cards] == ["item-1"]
            assert cards[0]["status"] == "Done"
        links = store.get_project_links("P1")
        assert all(l["project_updated_at"] == "2026-10-21T09:30:00Z"
                   for l in links)
        assert _count(store, "github_project_item_fields") == 0
        assert _count(store, "github_issue_events") == 0

    def test_newly_linked_repo_reads_once_and_gets_the_cards(self, store):
        rid2 = self._setup(store)
        client = self._Client()
        h = GitHubHarvester(store, client)
        self._cycle(h, HubConfig(repos=[_repo_cfg()]))
        assert client.lite_calls == ["P1"]
        assert store.list_project_items(rid2) == []
        # libs links the same board later: its new link forces one read.
        self._cycle(h, self._cfg())
        assert client.lite_calls == ["P1", "P1"]
        for rid in (1, rid2):
            assert [i["item_id"] for i in store.list_project_items(rid)] == [
                "item-1"]
        assert len(store.get_project_links("P1")) == 2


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
