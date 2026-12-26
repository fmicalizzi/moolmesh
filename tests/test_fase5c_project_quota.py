"""Fase 5c: Projects v2 GraphQL quota (one board read per cycle, updatedAt skip).

Synthetic acme fixtures only; no network.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig, load_config
from hub.harvesters.github_harvester import GitHubHarvester
from hub.integrations.github_client import GitHubClient


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


def _item(status="Todo"):
    return {
        "item_id": "item-1", "project_id": "P1", "project_title": "Board",
        "content_type": "Issue", "content_number": 7,
        "content_repo": "acme/widget", "title": "Issue 7", "status": status,
        "fields": [{"name": "Status", "type": "single_select",
                    "value": status}],
    }


class _QuotaClient:
    def __init__(self, updated="2026-12-25T10:00:00Z", item_status="Todo",
                 updated_fail=False, updated_method=True):
        self.updated = {"P1": updated}
        self.item_status = item_status
        self.updated_fail = updated_fail
        self.updated_calls = []
        self.item_calls = []
        self.repo_calls = 0
        self.repo_projects = {"widget": [{"id": "P1", "title": "Board",
                                          "number": 4}],
                              "libs": [{"id": "P1", "title": "Board",
                                        "number": 4}]}
        if not updated_method:
            self.get_projects_updated_at = None

    def graphql_blocked_seconds(self, owner=None):
        return 0.0

    def graphql_last_error(self, owner=None):
        return ""

    def get_repo_projects_v2(self, owner, repo):
        self.repo_calls += 1
        return list(self.repo_projects.get(repo, []))

    def get_owner_projects_v2(self, owner):
        return []

    def get_projects_updated_at(self, project_ids, owner=None):
        self.updated_calls.append((list(project_ids), owner))
        if self.updated_fail:
            return None
        return {pid: self.updated[pid] for pid in project_ids
                if pid in self.updated}

    def get_project_items(self, project_id, after=None):
        self.item_calls.append(project_id)
        return [_item(self.item_status)], None, False


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()


def _run_cycle(harvester, config):
    harvester._running = True
    # These tests exercise the opt-in full board read and status diffs.
    object.__setattr__(config, "github_board_fields", True)
    object.__setattr__(config, "github_status_history", True)
    with patch.object(harvester, "_get_cached_config", return_value=config):
        harvester._poll_all_repos(harvester._poll_projects)


def _age_last_read(store, project_id, minutes):
    old = (datetime.now(timezone.utc)
           - timedelta(minutes=minutes)).isoformat()
    conn = sqlite3.connect(str(store.db_path))
    conn.execute("UPDATE github_projects SET last_read_ok_at = ?"
                 " WHERE project_id = ?", (old, project_id))
    conn.commit()
    conn.close()


class TestProjectsUpdatedAtClient:
    def test_batches_ids_in_one_query_per_chunk_and_maps_updated_at(self):
        client = GitHubClient("t")
        calls = []

        def fake_graphql(query, variables=None, owner=None, **kw):
            calls.append((variables, owner))
            return {"nodes": [
                {"id": pid, "updatedAt": f"2026-12-25T10:0{i}:00Z"}
                for i, pid in enumerate(variables["ids"])]}

        with patch.object(client, "graphql", side_effect=fake_graphql):
            res = client.get_projects_updated_at(["P1", "P2"], owner="acme")
        assert res == {"P1": "2026-12-25T10:00:00Z",
                       "P2": "2026-12-25T10:01:00Z"}
        assert calls == [({"ids": ["P1", "P2"]}, "acme")]

    def test_chunks_over_100_and_missing_id_is_absent(self):
        client = GitHubClient("t")
        sizes = []

        def fake_graphql(query, variables=None, owner=None, **kw):
            sizes.append(len(variables["ids"]))
            return {"nodes": [{"id": variables["ids"][0],
                               "updatedAt": "2026-12-25T10:00:00Z"}]}

        ids = [f"P{i}" for i in range(150)]
        with patch.object(client, "graphql", side_effect=fake_graphql):
            res = client.get_projects_updated_at(ids, owner="acme")
        assert sizes == [100, 50]
        assert res == {"P0": "2026-12-25T10:00:00Z",
                       "P100": "2026-12-25T10:00:00Z"}

    def test_failure_returns_none(self):
        client = GitHubClient("t")
        with patch.object(client, "graphql", return_value=None):
            assert client.get_projects_updated_at(["P1"], owner="acme") is None

    def test_null_updated_at_and_missing_nodes_are_absent(self):
        client = GitHubClient("t")

        def fake_graphql(query, variables=None, owner=None, **kw):
            return {"nodes": [
                {"id": "P1", "updatedAt": None},
                {"id": "P2", "updatedAt": "2026-12-25T10:00:00Z"},
                {"id": "P3"},
                None,
            ]}

        with patch.object(client, "graphql", side_effect=fake_graphql):
            res = client.get_projects_updated_at(
                ["P1", "P2", "P3", "P4"], owner="acme")
        assert res == {"P2": "2026-12-25T10:00:00Z"}


class TestMultiRepoDedupe:
    def test_board_linked_to_several_repos_is_read_once_and_copied(self,
                                                                   store):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        rid3 = store.register_repo(_repo_cfg("/Users/u/work/acme/docs",
                                            "acme", "docs"))
        client = _QuotaClient()
        client.repo_projects["docs"] = [{"id": "P1", "title": "Board",
                                         "number": 4}]
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[
            _repo_cfg(),
            _repo_cfg("/Users/u/work/acme/libs", "acme", "libs"),
            _repo_cfg("/Users/u/work/acme/docs", "acme", "docs"),
        ])
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]  # one read per cycle, not per repo
        for rid in (1, rid2, rid3):
            cards = store.list_project_items(rid)
            assert [c["item_id"] for c in cards] == ["item-1"]
            assert cards[0]["status"] == "Todo"
        assert len(store.get_project_links("P1")) == 3

    def test_changed_linked_board_emits_one_diff_in_history(self, store):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg(),
                               _repo_cfg("/Users/u/work/acme/libs",
                                         "acme", "libs")])
        _run_cycle(h, cfg)
        client.updated["P1"] = "2026-12-25T11:00:00Z"
        client.item_status = "Done"
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1", "P1"]
        assert store.list_project_items(rid2)[0]["status"] == "Done"
        events = [e for e in store.get_issue_events(1, 7)
                  if e["event_type"] == "status_changed"]
        assert len(events) == 1
        assert (events[0]["old_value"], events[0]["new_value"],
                events[0]["source"]) == ("Todo", "Done", "diff")

    def test_skipped_board_recopies_missing_linked_repo_copy(self, store):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg(),
                               _repo_cfg("/Users/u/work/acme/libs",
                                         "acme", "libs")])
        _run_cycle(h, cfg)
        assert [c["item_id"] for c in store.list_project_items(rid2)] == [
            "item-1"]
        conn = sqlite3.connect(str(store.db_path))
        conn.execute("DELETE FROM github_project_items WHERE repo_id = ?",
                     (rid2,))
        conn.commit()
        conn.close()
        _run_cycle(h, cfg)  # unchanged: skipped, but the copy is restored
        assert client.item_calls == ["P1"]
        copied = store.list_project_items(rid2)
        assert [c["item_id"] for c in copied] == ["item-1"]
        assert copied[0]["fields"] == [{
            "name": "Status", "type": "single_select", "value": "Todo",
            "date": None, "number": None, "detail": {}}]

    def test_unchanged_board_is_skipped_by_batched_updated_at(self, store):
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]
        assert client.updated_calls == [(["P1"], "acme")]
        # Second cycle: updatedAt unchanged -> no item pagination.
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]
        assert len(client.updated_calls) == 2
        assert [c["item_id"] for c in store.list_project_items(1)] == [
            "item-1"]

    def test_changed_updated_at_reads_cards_and_diff_reaches_history(
            self, store):
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        _run_cycle(h, cfg)
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]
        # The board reports a new updatedAt and the card moved column.
        client.updated["P1"] = "2026-12-25T11:00:00Z"
        client.item_status = "Done"
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1", "P1"]
        card = store.list_project_items(1)[0]
        assert card["status"] == "Done"
        events = [e for e in store.get_issue_events(1, 7)
                  if e["event_type"] == "status_changed"]
        assert len(events) == 1
        assert (events[0]["field"], events[0]["old_value"],
                events[0]["new_value"], events[0]["source"],
                events[0]["project_id"]) == ("Status", "Todo", "Done",
                                             "diff", "P1")

    def test_periodic_full_refresh_reads_unchanged_board(self, store):
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]
        _age_last_read(store, "P1", 31)
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1", "P1"]

    def test_full_refresh_minutes_configurable_and_zero_disables(self, store):
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()],
                        github_project_full_refresh_minutes=0)
        _run_cycle(h, cfg)
        _age_last_read(store, "P1", 600)
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1"]  # unchanged + disabled refresh

        cfg2 = HubConfig(repos=[_repo_cfg()],
                         github_project_full_refresh_minutes=5)
        _age_last_read(store, "P1", 6)
        _run_cycle(h, cfg2)
        assert client.item_calls == ["P1", "P1"]

    def test_updated_at_check_failure_forces_full_read(self, store):
        client = _QuotaClient(updated_fail=True)
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        _run_cycle(h, cfg)
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1", "P1"]

    def test_client_without_updated_at_falls_back_to_full_read(self, store):
        client = _QuotaClient(updated_method=False)
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()])
        _run_cycle(h, cfg)
        _run_cycle(h, cfg)
        assert client.item_calls == ["P1", "P1"]

    def test_missing_updated_at_for_one_board_reads_only_that_board(
            self, store):
        rid2 = store.register_repo(_repo_cfg("/Users/u/work/acme/libs",
                                            "acme", "libs"))
        client = _QuotaClient()
        client.repo_projects["libs"] = [{"id": "P2", "title": "Other",
                                         "number": 5}]
        client.updated = {"P1": "2026-12-25T10:00:00Z"}
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg(),
                               _repo_cfg("/Users/u/work/acme/libs",
                                         "acme", "libs")])
        _run_cycle(h, cfg)  # baseline for both
        assert sorted(client.item_calls) == ["P1", "P2"]
        client.item_calls.clear()
        _run_cycle(h, cfg)  # P1 unchanged, P2 has no updatedAt -> read
        assert client.item_calls == ["P2"]


class TestProjectPollConfig:
    def test_interval_seconds_parsed_default_60_and_used_by_harvester(
            self, tmp_path):
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text('[github]\nproject_interval_seconds = 900\n'
                            'project_full_refresh_minutes = 15\n')
        with patch("hub.config.CONFIG_PATH", cfg_file):
            cfg = load_config()
        assert cfg.github_project_interval_seconds == 900
        assert cfg.github_project_full_refresh_minutes == 15

        default_file = tmp_path / "empty.toml"
        default_file.write_text("[github]\n")
        with patch("hub.config.CONFIG_PATH", default_file):
            default = load_config()
        assert default.github_project_interval_seconds == 60
        assert default.github_project_full_refresh_minutes == 30

        h = GitHubHarvester(None, _QuotaClient())
        with patch.object(h, "_get_cached_config", return_value=cfg):
            assert h._project_interval_seconds() == 900
            assert h._project_full_refresh_seconds() == 900

    def test_interval_invalid_falls_back_to_60(self, tmp_path):
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text('[github]\nproject_interval_seconds = 0\n'
                            'project_full_refresh_minutes = -3\n')
        with patch("hub.config.CONFIG_PATH", cfg_file):
            cfg = load_config()
        assert cfg.github_project_interval_seconds == 60
        assert cfg.github_project_full_refresh_minutes == 30

    def test_loop_waits_configured_interval(self, store):
        client = _QuotaClient()
        h = GitHubHarvester(store, client)
        cfg = HubConfig(repos=[_repo_cfg()],
                        github_project_interval_seconds=900)
        waits = []

        def fake_wait(seconds):
            waits.append(seconds)
            h._running = False
            return True

        h._running = True
        with patch.object(h, "_get_cached_config", return_value=cfg), \
             patch.object(h._stop_event, "wait", side_effect=fake_wait):
            h._loop_projects()
        assert waits and waits[0] == 900


class TestMigration14:
    def test_additive_column_and_idempotent(self, tmp_path):
        db = tmp_path / "github.db"
        store = GitStore(db_path=db)
        store.register_repo(_repo_cfg())
        store.upsert_projects(1, [{"id": "P1", "owner": "acme",
                                   "number": 4, "title": "Board"}])
        store.close()
        conn = sqlite3.connect(db)
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_projects)")}
        versions = [r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        assert "project_updated_at" in cols
        assert versions == list(range(1, 15))
        conn.close()
        # Opening again does not re-run migrations nor lose the row.
        store = GitStore(db_path=db)
        assert store.get_project_links("P1")[0]["project_updated_at"] == ""
        store.close()
