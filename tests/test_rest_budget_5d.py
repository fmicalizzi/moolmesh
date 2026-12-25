"""Fase 5d: REST quota budget, no-harvest mode and configurable intervals.

Synthetic fixtures only; no network.
"""
from __future__ import annotations

import json
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from hub import daemon
from hub.cache.git_store import GitStore
from hub.config import (
    HubConfig, RepoConfig, load_config, no_harvest_enabled, save_config,
)
from hub.harvesters.github_harvester import GitHubHarvester
from hub.integrations.github_client import GitHubClient


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


def _response(items, etag='"e"', remaining=None, reset=None):
    resp = MagicMock()
    resp.status = 200
    resp.headers = {"ETag": etag}
    if remaining is not None:
        resp.headers["X-RateLimit-Remaining"] = str(remaining)
    if reset is not None:
        resp.headers["X-RateLimit-Reset"] = str(reset)
    resp.read.return_value = json.dumps(items).encode()
    return resp


def _not_modified(etag='"e"'):
    from urllib.error import HTTPError
    resp = MagicMock()
    resp.code = 304
    resp.headers = {"ETag": etag}
    resp.read.return_value = b""
    return HTTPError(url="", code=304, msg="Not Modified", hdrs=resp.headers,
                     fp=BytesIO(b""))


class TestMilestoneEtag:
    def test_list_milestones_sends_if_none_match(self):
        client = GitHubClient("t")
        with patch("urllib.request.urlopen",
                   return_value=_response([])) as mock_urlopen:
            status, data, etag = client.list_milestones(
                "acme", "widget", etag='"prev"')
        assert status == 200 and data == [] and etag == '"e"'
        request = mock_urlopen.call_args[0][0]
        assert request.get_header("If-none-match") == '"prev"'

    def test_list_milestones_304_returns_etag(self):
        client = GitHubClient("t")
        with patch("urllib.request.urlopen", side_effect=_not_modified()):
            status, data, etag = client.list_milestones(
                "acme", "widget", etag='"prev"')
        assert status == 304 and data is None and etag == '"prev"'

    def test_harvester_stores_etag_and_skips_upsert_on_304(self, tmp_path):
        store = GitStore(db_path=tmp_path / "github.db")
        store.register_repo(_repo_cfg())
        try:
            client = MagicMock()
            client.list_milestones.side_effect = [
                (200, [{"number": 1, "title": "v1", "state": "open",
                        "due_on": None, "open_issues": 1,
                        "closed_issues": 0,
                        "updated_at": "2026-12-25T10:00:00Z"}], '"m1"'),
                (304, None, '"m1"'),
            ]
            h = GitHubHarvester(store, client)
            h._poll_milestones(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            assert client.list_milestones.call_args_list[0].kwargs["etag"] is None
            assert client.list_milestones.call_args_list[1].kwargs["etag"] == '"m1"'
            assert h._etags["acme/widget/milestones"] == '"m1"'
            assert len(store.get_milestones(1)) == 1
        finally:
            store.close()


class TestIssuesPaginationBoundary:
    def test_changed_poll_stops_once_page_reaches_known_items(self):
        client = GitHubClient("t")
        first_page = [
            {"number": n, "updated_at": f"2026-12-25T10:{59 - (n % 60):02d}:00Z"}
            for n in range(100)
        ]
        first_page.sort(key=lambda i: i["updated_at"], reverse=True)
        second_page = [{"number": 200 + n,
                        "updated_at": "2026-12-24T10:00:00Z"}
                       for n in range(5)]
        with patch("urllib.request.urlopen",
                   side_effect=[_response(first_page), _response(second_page)]) as u:
            status, data, _ = client.list_issues("acme", "widget")
        assert status == 200 and len(data) == 105 and u.call_count == 2

        changed = [{"number": 999,
                    "updated_at": "2026-12-25T12:00:00Z"}]
        changed += [{"number": 500 + n,
                     "updated_at": "2026-12-25T09:00:00Z"}
                    for n in range(99)]
        with patch("urllib.request.urlopen",
                   return_value=_response(changed)) as u:
            status, data, _ = client.list_issues("acme", "widget")
        assert status == 200 and len(data) == 100
        assert u.call_count == 1

    def test_backfill_still_reads_every_page(self):
        client = GitHubClient("t")
        page1 = [{"number": n, "updated_at": "2026-12-20T10:00:00Z"}
                 for n in range(100)]
        page2 = [{"number": 100, "updated_at": "2026-12-19T10:00:00Z"}]
        # Prime the known top with an incremental poll first.
        with patch("urllib.request.urlopen", side_effect=[
                _response(page1), _response([])]):
            client.list_issues("acme", "widget")
        with patch("urllib.request.urlopen",
                   side_effect=[_response(page1), _response(page2)]) as u:
            status, data, _ = client.list_issues("acme", "widget",
                                                 max_pages=None)
        assert status == 200 and len(data) == 101 and u.call_count == 2


class TestMinRemaining:
    def test_default_zero_never_pauses(self):
        client = GitHubClient("t")
        page = _response([], remaining=1, reset=2000)
        with patch("urllib.request.urlopen", side_effect=[page, page]), \
             patch("hub.integrations.github_client.time.sleep") as sleep:
            client.rest_get("/repos/acme/widget")
            client.rest_get("/repos/acme/widget")
        sleep.assert_not_called()

    def test_pauses_until_reset_when_below_floor(self):
        client = GitHubClient("t", min_remaining=1500)
        now = 1000.0
        low = _response([], remaining=900, reset=now + 60)
        ok = _response([], remaining=4999, reset=now + 3600)
        with patch("urllib.request.urlopen", side_effect=[low, ok]) as u, \
             patch("hub.integrations.github_client.time.time",
                   return_value=now), \
             patch("hub.integrations.github_client.time.sleep") as sleep:
            client.rest_get("/repos/acme/widget")
            client.rest_get("/repos/acme/widget")
        assert u.call_count == 2
        sleep.assert_called_once_with(61.0)

    def test_above_floor_does_not_pause(self):
        client = GitHubClient("t", min_remaining=1500)
        ok = _response([], remaining=1500, reset=2000)
        with patch("urllib.request.urlopen", side_effect=[ok, ok]), \
             patch("hub.integrations.github_client.time.sleep") as sleep:
            client.rest_get("/repos/acme/widget")
            client.rest_get("/repos/acme/widget")
        sleep.assert_not_called()

    def test_graphql_ignores_rest_floor(self):
        client = GitHubClient("t", min_remaining=1500)
        now = 1000.0
        low = _response([], remaining=100, reset=now + 60)
        gql = _response({"data": {"viewer": {"login": "u"}}})
        with patch("urllib.request.urlopen", side_effect=[low, gql]), \
             patch("hub.integrations.github_client.time.time",
                   return_value=now), \
             patch("hub.integrations.github_client.time.sleep") as sleep:
            client.rest_get("/repos/acme/widget")
            assert client.graphql("query { viewer { login } }") == {
                "viewer": {"login": "u"}}
        sleep.assert_not_called()


class TestRestConfig:
    def test_rest_keys_roundtrip_and_defaults(self, tmp_path, monkeypatch):
        import hub.config as config_module
        monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.toml")
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        cfg = HubConfig(
            github_issues_interval_seconds=30,
            github_milestones_interval_seconds=120,
            github_min_remaining=1500,
            no_harvest=True,
        )
        save_config(cfg)
        text = (tmp_path / "config.toml").read_text(encoding="utf-8")
        assert "issues_interval_seconds = 30" in text
        assert "milestones_interval_seconds = 120" in text
        assert "min_remaining = 1500" in text
        assert "no_harvest = true" in text
        loaded = load_config()
        assert loaded.github_issues_interval_seconds == 30
        assert loaded.github_milestones_interval_seconds == 120
        assert loaded.github_min_remaining == 1500
        assert loaded.no_harvest is True

        defaults = HubConfig()
        assert defaults.github_issues_interval_seconds == 60
        assert defaults.github_milestones_interval_seconds == 60
        assert defaults.github_min_remaining == 0
        assert defaults.no_harvest is False

    def test_invalid_values_fall_back(self, tmp_path):
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text(
            '[github]\nissues_interval_seconds = 0\n'
            'milestones_interval_seconds = -5\nmin_remaining = -1\n'
            '[daemon]\nno_harvest = "yes"\n', encoding="utf-8")
        with patch("hub.config.CONFIG_PATH", cfg_file):
            cfg = load_config()
        assert cfg.github_issues_interval_seconds == 60
        assert cfg.github_milestones_interval_seconds == 60
        assert cfg.github_min_remaining == 0
        assert cfg.no_harvest is False

    def test_interval_helpers_use_config(self):
        h = GitHubHarvester(None, MagicMock())
        cfg = HubConfig(github_issues_interval_seconds=30,
                        github_milestones_interval_seconds=120)
        with patch.object(h, "_get_cached_config", return_value=cfg):
            assert h._issues_interval_seconds() == 30
            assert h._milestones_interval_seconds() == 120
        with patch.object(h, "_get_cached_config", return_value=HubConfig()):
            assert h._issues_interval_seconds() == 60
            assert h._milestones_interval_seconds() == 60

    def test_no_harvest_env_wins(self, monkeypatch):
        monkeypatch.delenv("MOOLMESH_NO_HARVEST", raising=False)
        assert no_harvest_enabled(HubConfig()) is False
        assert no_harvest_enabled(HubConfig(no_harvest=True)) is True
        monkeypatch.setenv("MOOLMESH_NO_HARVEST", "1")
        assert no_harvest_enabled(HubConfig(no_harvest=False)) is True
        monkeypatch.setenv("MOOLMESH_NO_HARVEST", "0")
        assert no_harvest_enabled(HubConfig(no_harvest=True)) is False


class TestNoHarvestDashboard:
    def test_server_without_harvest_starts_no_collectors(self, monkeypatch,
                                                         tmp_path):
        from hub.dashboard.server import DashboardServer
        monkeypatch.delenv("MOOLMESH_NO_HARVEST", raising=False)
        monkeypatch.setattr("hub.config.load_config", lambda: HubConfig(
            repos=[_repo_cfg()], github_token="tok"))
        srv = DashboardServer(host="127.0.0.1", port=0, harvest=False)
        try:
            assert srv.harvest is False
            assert srv.watchers == []
            assert srv.git_harvester is None
            assert srv.github_harvester is None
            assert srv.workspace_watcher is None
            assert srv.workspace_attributor is None
            assert srv.git_store is not None  # read side still serves data
        finally:
            if srv.git_store:
                srv.git_store.close()
            srv.event_store.close()

    def test_env_disables_harvest_even_when_enabled(self, monkeypatch):
        from hub.dashboard.server import DashboardServer
        monkeypatch.setenv("MOOLMESH_NO_HARVEST", "1")
        monkeypatch.setattr("hub.config.load_config", lambda: HubConfig())
        srv = DashboardServer(host="127.0.0.1", port=0)
        try:
            assert srv.harvest is False
            assert srv.watchers == []
        finally:
            srv.event_store.close()

    def test_daemonize_forwards_no_harvest_foreground(self, monkeypatch, tmp_path):
        monkeypatch.setattr(daemon, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(daemon, "LOG_FILE", tmp_path / "daemon.log")
        monkeypatch.setattr(daemon, "_is_supervised", lambda: True)
        captured = {}

        def fake_run(host, port, project_filter, providers, *,
                     fixed_port=False, no_harvest=False):
            captured["no_harvest"] = no_harvest
            return 1

        monkeypatch.setattr(daemon, "_run_foreground", fake_run)
        pid = daemon.daemonize("127.0.0.1", 0, None, None,
                               foreground=True, no_harvest=True)
        assert pid == 1 and captured["no_harvest"] is True
