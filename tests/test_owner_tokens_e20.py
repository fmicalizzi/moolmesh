"""One GitHub token per owner (E20 change 4) — synthetic, no network."""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from hub.config import HubConfig, get_github_token, get_github_tokens
from hub.integrations.github_client import GitHubClient


def _response(payload, status: int = 200):
    resp = MagicMock()
    resp.status = status
    resp.headers = {"ETag": '"e"'}
    resp.read.return_value = json.dumps(payload).encode()
    return resp


class TestConfigTokens:
    def test_roundtrip_file_and_env_specs(self, tmp_path, monkeypatch):
        from hub import config as config_module
        cfg_path = tmp_path / "config.toml"
        monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        cfg = HubConfig(github_tokens={
            "acme": "file:/run/secrets/acme",
            "globex": "env:GLOBEX_TOKEN",
        })
        config_module.save_config(cfg)
        text = cfg_path.read_text()
        assert "[github.tokens]" in text
        assert '"acme" = "file:/run/secrets/acme"' in text
        assert '"globex" = "env:GLOBEX_TOKEN"' in text
        loaded = config_module.load_config()
        assert loaded.github_tokens == cfg.github_tokens

    def test_empty_tokens_are_not_written(self, tmp_path, monkeypatch):
        from hub import config as config_module
        cfg_path = tmp_path / "config.toml"
        monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        config_module.save_config(HubConfig())
        assert "[github.tokens]" not in cfg_path.read_text()

    def test_resolves_file_env_and_omits_unreadable(self, tmp_path, monkeypatch,
                                                    caplog):
        secret = tmp_path / "acme"
        secret.write_text("acme-secret-token\n", encoding="utf-8")
        monkeypatch.setenv("GLOBEX_SECRET_TOKEN", "globex-secret-token")
        cfg = HubConfig(github_tokens={
            "acme": f"file:{secret}",
            "Globex": "env:GLOBEX_SECRET_TOKEN",
            "initech": "file:/no/such/file",
        })
        tokens = get_github_tokens(cfg)
        assert tokens == {"acme": "acme-secret-token",
                          "Globex": "globex-secret-token"}
        # No secret value leaks into warnings.
        assert "acme-secret-token" not in caplog.text
        assert "globex-secret-token" not in caplog.text

    def test_token_for_owner_and_fallback(self, tmp_path, monkeypatch):
        secret = tmp_path / "acme"
        secret.write_text("acme-token", encoding="utf-8")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_TOKEN_FILE", raising=False)
        cfg = HubConfig(github_token="global-config-token",
                        github_tokens={"acme": f"file:{secret}"})
        assert get_github_token(cfg, "acme") == "acme-token"
        assert get_github_token(cfg, "ACME") == "acme-token"
        assert get_github_token(cfg, "globex") == "global-config-token"
        assert get_github_token(cfg) == "global-config-token"

    def test_owner_without_global_falls_back_to_env(self, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "env-global")
        cfg = HubConfig(github_tokens={"acme": "env:ACME_MISSING"})
        assert get_github_token(cfg, "acme") == "env-global"


class TestClientTokenRouting:
    def _client(self):
        return GitHubClient("global-token", owner_tokens={
            "acme": "acme-token",
            "Globex": "globex-token",
        })

    def test_token_for_owner_case_insensitive_and_fallback(self):
        c = self._client()
        assert c.token_for_owner("acme") == "acme-token"
        assert c.token_for_owner("ACME") == "acme-token"
        assert c.token_for_owner("globex") == "globex-token"
        assert c.token_for_owner("initech") == "global-token"
        assert c.token_for_owner(None) == "global-token"
        c2 = GitHubClient(None, owner_tokens={"acme": "acme-token"})
        assert c2.token_for_owner("acme") == "acme-token"
        assert c2.token_for_owner("other") == ""

    @staticmethod
    def _auth(mock_urlopen):
        req = mock_urlopen.call_args.args[0]
        return req.get_header("Authorization")

    def test_rest_request_uses_owner_token(self):
        c = self._client()
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_issues("acme", "widget")
            assert self._auth(u) == "Bearer acme-token"
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_issues("Globex", "widget")
            assert self._auth(u) == "Bearer globex-token"
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_issues("initech", "widget")
            assert self._auth(u) == "Bearer global-token"
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_owner_repos("acme")
            assert self._auth(u) == "Bearer acme-token"

    def test_graphql_uses_owner_from_variables(self):
        c = self._client()
        body = {"data": {"repository": {"projectsV2": {
            "nodes": [], "pageInfo": {"hasNextPage": False}}}}}
        with patch("urllib.request.urlopen", return_value=_response(body)) as u:
            c.get_repo_projects_v2("acme", "widget")
            assert self._auth(u) == "Bearer acme-token"
        # No owner variable: the fallback token is used.
        with patch("urllib.request.urlopen",
                   return_value=_response({"data": {"viewer": {"login": "x"}}})) as u:
            c.graphql("query { viewer { login } }")
            assert self._auth(u) == "Bearer global-token"

    def test_project_items_remember_project_owner(self):
        c = self._client()
        projects = {"data": {"repository": {"projectsV2": {
            "nodes": [{"id": "PVT_1", "title": "Board", "number": 4}],
            "pageInfo": {"hasNextPage": False}}}}}
        items = {"data": {"node": {"items": {
            "nodes": [], "pageInfo": {"hasNextPage": False}}}}}
        with patch("urllib.request.urlopen",
                   return_value=_response(projects)) as u:
            c.get_repo_projects_v2("acme", "widget")
            assert self._auth(u) == "Bearer acme-token"
        with patch("urllib.request.urlopen", return_value=_response(items)) as u:
            c.get_project_items("PVT_1")
            assert self._auth(u) == "Bearer acme-token"

    def test_project_lookup_by_owner_uses_that_owner_token(self):
        c = self._client()
        body = {"data": {"organization": None,
                         "user": {"projectV2": {"id": "PVT_2", "title": "x",
                                                "number": 1}}}}
        with patch("urllib.request.urlopen", return_value=_response(body)) as u:
            c.get_project_by_owner_number("Globex", 1)
            assert self._auth(u) == "Bearer globex-token"

    def test_timeline_and_comments_pick_owner_token(self):
        c = self._client()
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_issue_timeline("acme", "widget", 1)
            assert self._auth(u) == "Bearer acme-token"
        with patch("urllib.request.urlopen", return_value=_response([])) as u:
            c.list_issue_comments("Globex", "widget")
            assert self._auth(u) == "Bearer globex-token"


class TestCallerWiring:
    def test_cli_client_gets_owner_tokens(self, tmp_path, monkeypatch):
        from hub import cli
        secret = tmp_path / "acme"
        secret.write_text("acme-token", encoding="utf-8")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_TOKEN_FILE", raising=False)
        cfg = HubConfig(github_tokens={"acme": f"file:{secret}"})
        with patch("hub.integrations.github_client.GitHubClient") as gc:
            cli._github_client_for(cfg, False)
        gc.assert_called_once()
        args, kwargs = gc.call_args
        assert not args[0]  # no global token (None or "")
        assert kwargs["owner_tokens"] == {"acme": "acme-token"}
