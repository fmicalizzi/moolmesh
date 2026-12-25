"""Fase 5d: REST quota budget, no-harvest mode and configurable intervals.

Synthetic fixtures only; no network.
"""
from __future__ import annotations

import http.client
import http.server
import json
import threading
import time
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

    def test_milestones_200_updates_and_304_leaves_data_untouched(self, tmp_path):
        store = GitStore(db_path=tmp_path / "github.db")
        store.register_repo(_repo_cfg())
        try:
            first = {"number": 1, "title": "v1", "state": "open",
                     "due_on": None, "open_issues": 1,
                     "closed_issues": 0,
                     "updated_at": "2026-12-25T10:00:00Z"}
            changed = dict(first, title="v2", open_issues=2,
                           updated_at="2026-12-25T11:00:00Z")
            client = MagicMock()
            client.list_milestones.side_effect = [
                (200, [first], '"m1"'),
                (304, None, '"m1"'),
                (200, [changed], '"m2"'),
                (304, None, '"m2"'),
            ]
            h = GitHubHarvester(store, client)
            h._poll_milestones(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            assert [(m["title"], m["open_issues"])
                    for m in store.get_milestones(1)] == [("v1", 1)]
            h._poll_milestones(1, "acme", "widget")
            h._poll_milestones(1, "acme", "widget")
            assert [(m["title"], m["open_issues"])
                    for m in store.get_milestones(1)] == [("v2", 2)]
            assert [c.kwargs["etag"] for c in
                    client.list_milestones.call_args_list] == [
                None, '"m1"', '"m1"', '"m2"']
            assert h._etags["acme/widget/milestones"] == '"m2"'
        finally:
            store.close()

    def test_milestone_etags_are_per_repo_and_in_memory(self, tmp_path):
        store = GitStore(db_path=tmp_path / "github.db")
        store.register_repo(_repo_cfg())
        try:
            client = MagicMock()
            client.list_milestones.side_effect = [
                (200, [], '"a"'), (200, [], '"b"'), (200, [], '"c"'),
            ]
            h = GitHubHarvester(store, client)
            h._poll_milestones(1, "acme", "widget")
            h._poll_milestones(2, "acme", "gadget")
            assert h._etags == {"acme/widget/milestones": '"a"',
                                "acme/gadget/milestones": '"b"'}
            restarted = GitHubHarvester(store, client)
            assert restarted._etags == {}
            restarted._poll_milestones(1, "acme", "widget")
            assert client.list_milestones.call_args.kwargs["etag"] is None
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

    def test_issue_moved_to_page2_between_polls_is_not_lost(self, tmp_path):
        from hub.harvesters.github_harvester import shape_issues

        def it(n, upd):
            return {"number": n, "title": f"i{n}", "state": "open",
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": upd, "user": {"login": "u"},
                    "assignees": [], "labels": []}

        client = GitHubClient("t")
        page1 = [it(n, f"2026-12-25T10:{60 - n:02d}:00Z")
                 for n in range(1, 101)]
        moved = it(200, "2026-12-24T10:00:00Z")
        with patch("urllib.request.urlopen",
                   side_effect=[_response(page1), _response([moved])]) as u:
            status, first, _ = client.list_issues("acme", "widget")
        assert status == 200 and u.call_count == 2

        store = GitStore(db_path=tmp_path / "github.db")
        store.register_repo(_repo_cfg())
        try:
            store.upsert_issues(1, shape_issues(first))
            before = store.get_issue_updated_map(1)[200]
            # Poll 2: a new top pushes old items down; page 1 stops the read,
            # but the moved item was already stored and is not deleted.
            changed = [it(999, "2026-12-25T11:00:00Z")] + page1[:99]
            with patch("urllib.request.urlopen",
                       return_value=_response(changed)) as u:
                status, second, _ = client.list_issues("acme", "widget")
            assert status == 200 and u.call_count == 1
            store.upsert_issues(1, shape_issues(second))
            assert store.get_issue_updated_map(1)[200] == before

            # Poll 3: the moved item changes -> it moves to page 1 and is read.
            updated = it(200, "2026-12-25T12:00:00Z")
            p3 = [updated] + changed[:99]
            with patch("urllib.request.urlopen",
                       return_value=_response(p3)) as u:
                status, third, _ = client.list_issues("acme", "widget")
            assert status == 200 and u.call_count == 1
            assert any(i["number"] == 200 for i in third)
            store.upsert_issues(1, shape_issues(third))
            assert store.get_issue_updated_map(1)[200] != before

            # Poll 4: >100 items change at once, so the moved item lands on
            # page 2; page 1's bottom is newer than the previous top, so the
            # read continues and the changed item is fetched.
            wave1 = [it(1000 + n, f"2026-12-25T13:{n % 60:02d}:00Z")
                     for n in range(100)]
            wave2 = [it(200, "2026-12-25T12:59:00Z")]
            with patch("urllib.request.urlopen",
                       side_effect=[_response(wave1), _response(wave2)]) as u:
                status, fourth, _ = client.list_issues("acme", "widget")
            assert status == 200 and u.call_count == 2
            assert any(i["number"] == 200
                       and i["updated_at"] == "2026-12-25T12:59:00Z"
                       for i in fourth)
        finally:
            store.close()


class TestCommentsPaginationBoundary:
    @staticmethod
    def _comment(n, upd):
        return {"id": n, "updated_at": upd, "body": "",
                "issue_url": "https://api.github.com/repos/acme/widget/issues/1"}

    def test_comments_stop_paging_at_known_items_and_backfill_reads_all(self):
        client = GitHubClient("t")
        page1 = [self._comment(n, f"2026-12-25T10:{59 - n:02d}:00Z")
                 for n in range(100)]
        page2 = [self._comment(100 + n, "2026-12-24T10:00:00Z")
                 for n in range(5)]
        with patch("urllib.request.urlopen",
                   side_effect=[_response(page1), _response(page2)]) as u:
            status, data, _ = client.list_issue_comments("acme", "widget")
        assert status == 200 and len(data) == 105 and u.call_count == 2

        changed = [self._comment(999, "2026-12-25T12:00:00Z")] + [
            self._comment(n, "2026-12-25T09:00:00Z") for n in range(99)]
        with patch("urllib.request.urlopen",
                   return_value=_response(changed)) as u:
            status, data, _ = client.list_issue_comments("acme", "widget")
        assert status == 200 and len(data) == 100 and u.call_count == 1

        with patch("urllib.request.urlopen",
                   side_effect=[_response(changed), _response(page2)]) as u:
            status, data, _ = client.list_issue_comments(
                "acme", "widget", max_pages=None)
        assert status == 200 and len(data) == 105 and u.call_count == 2


class TestMinRemaining:
    def test_default_zero_never_pauses(self):
        client = GitHubClient("t")
        now = time.time()
        page = _response([], remaining=1, reset=now + 3600)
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
        ok = _response([], remaining=1500, reset=time.time() + 3600)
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

    def test_no_harvest_serves_all_screens_and_api_without_network(
            self, monkeypatch):
        from hub.dashboard.server import DashboardServer
        monkeypatch.delenv("MOOLMESH_NO_HARVEST", raising=False)
        monkeypatch.setattr("hub.config.load_config", lambda: HubConfig(
            repos=[_repo_cfg()], github_token="tok", tmux_enabled=True))
        calls = []

        def fail_urlopen(req, *args, **kwargs):
            calls.append(getattr(req, "full_url", str(req)))
            raise AssertionError("network call during no-harvest")

        monkeypatch.setattr("urllib.request.urlopen", fail_urlopen)
        srv = DashboardServer(host="127.0.0.1", port=0, harvest=False)
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                srv._make_handler())
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            screens = ("/", "/projects", "/analytics", "/timeline",
                       "/portfolio", "/tmux", "/coordination")
            apis = ("/api/stats", "/api/sessions", "/api/repos",
                    "/api/freshness", "/api/coordination/overview",
                    "/api/github/issues", "/health")
            for path in screens + apis:
                conn = http.client.HTTPConnection("127.0.0.1", port,
                                                  timeout=5)
                try:
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    body = resp.read()
                finally:
                    conn.close()
                assert resp.status == 200, path
                if path == "/health":
                    health = json.loads(body)
                    assert health["status"] == "healthy"
                    assert health["watchers"] == {}
                    assert health["mode"] == "no-harvest"
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)
            if srv.git_store:
                srv.git_store.close()
            srv.event_store.close()
        assert calls == []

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
