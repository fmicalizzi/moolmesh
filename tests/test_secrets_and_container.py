"""Container mode and secret-by-file helpers (E20 change 7) — no network."""
from __future__ import annotations

from pathlib import Path

import pytest

from hub import daemon
from hub.config import HubConfig, github_only_enabled
from hub.secrets import env_secret, read_secret_file, resolve_secret
from hub.tmux.llm import LLMServer, resolve_key


class TestDockerArtifacts:
    def test_dockerfile_contract(self):
        root = Path(__file__).resolve().parent.parent
        text = (root / "Dockerfile").read_text(encoding="utf-8")
        assert "FROM python:3.12-slim" in text
        assert "--no-deps" in text
        assert "USER mool" in text
        assert "HOME=/data" in text
        assert 'VOLUME ["/data"]' in text
        assert "EXPOSE 5200" in text
        assert "HEALTHCHECK" in text and "/health" in text
        assert 'CMD ["mool", "daemon", "start", "--host", "0.0.0.0", "--port", "5200"]' in text
        # EXPOSE is documentation only; no runtime publish is configured.
        assert "docker run -p" not in text and "--publish" not in text

    def test_dockerignore_excludes_local_state(self):
        root = Path(__file__).resolve().parent.parent
        text = (root / ".dockerignore").read_text(encoding="utf-8")
        for item in (".git", ".venv", "tests", "*.db", "__pycache__"):
            assert item in text.splitlines()


class TestContainerDetection:
    def _clean_env(self, monkeypatch):
        for name in ("INVOCATION_ID", "NOTIFY_SOCKET", "MOOLMESH_FOREGROUND",
                     "container"):
            monkeypatch.delenv(name, raising=False)

    def test_markers_and_explicit_env(self, monkeypatch):
        self._clean_env(monkeypatch)
        monkeypatch.setattr(daemon.os.path, "exists", lambda p: False)
        assert daemon._in_container() is False
        assert daemon._is_supervised() is False

        monkeypatch.setenv("MOOLMESH_FOREGROUND", "1")
        assert daemon._in_container() is True
        assert daemon._is_supervised() is True
        monkeypatch.delenv("MOOLMESH_FOREGROUND")
        monkeypatch.setenv("container", "podman")
        assert daemon._in_container() is True
        assert daemon._is_supervised() is True
        monkeypatch.delenv("container")

        monkeypatch.setattr(
            daemon.os.path, "exists", lambda p: p == "/.dockerenv")
        assert daemon._in_container() is True
        assert daemon._is_supervised() is True
        monkeypatch.setattr(
            daemon.os.path, "exists", lambda p: p == "/run/.containerenv")
        assert daemon._in_container() is True

    def test_systemd_still_detected(self, monkeypatch):
        self._clean_env(monkeypatch)
        monkeypatch.setattr(daemon.os.path, "exists", lambda p: False)
        monkeypatch.setenv("INVOCATION_ID", "abc")
        assert daemon._is_supervised() is True


class TestGithubOnly:
    def test_config_and_env_override(self, monkeypatch):
        monkeypatch.delenv("MOOLMESH_GITHUB_ONLY", raising=False)
        assert github_only_enabled(HubConfig()) is False
        assert github_only_enabled(HubConfig(github_only=True)) is True
        monkeypatch.setenv("MOOLMESH_GITHUB_ONLY", "1")
        assert github_only_enabled(HubConfig(github_only=False)) is True
        monkeypatch.setenv("MOOLMESH_GITHUB_ONLY", "0")
        assert github_only_enabled(HubConfig(github_only=True)) is False

    def test_config_roundtrip(self, tmp_path, monkeypatch):
        from hub import config as config_module
        cfg_path = tmp_path / "config.toml"
        monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        cfg = HubConfig(github_only=True)
        config_module.save_config(cfg)
        assert "github_only = true" in cfg_path.read_text()
        assert config_module.load_config().github_only is True

    def test_dashboard_skips_local_watchers_in_github_only(self, monkeypatch,
                                                           tmp_path):
        from hub.dashboard.server import DashboardServer
        monkeypatch.delenv("MOOLMESH_GITHUB_ONLY", raising=False)
        monkeypatch.setattr("hub.config.load_config",
                            lambda: HubConfig(github_only=True))
        srv = DashboardServer(host="127.0.0.1", port=0)
        try:
            assert srv.watchers == []
            assert srv.watchers_health() == ({}, False)
        finally:
            if srv.workspace_store:
                srv.workspace_store.close()
            if srv.git_store:
                srv.git_store.close()
            srv.event_store.close()


class TestSecretsByFile:
    def test_resolve_file_env_and_literal(self, tmp_path, monkeypatch):
        path = tmp_path / "secret"
        path.write_text("  s3cr3t\n", encoding="utf-8")
        assert read_secret_file(path) == "s3cr3t"
        assert resolve_secret(f"file:{path}") == "s3cr3t"
        monkeypatch.setenv("E20_TEST_SECRET", "from-env")
        assert resolve_secret("env:E20_TEST_SECRET") == "from-env"
        assert resolve_secret("literal") == "literal"
        assert resolve_secret("file:/does/not/exist") == ""
        assert resolve_secret("") == "" and resolve_secret(None) == ""

    def test_env_secret_file_variant_wins(self, tmp_path, monkeypatch):
        path = tmp_path / "tok"
        path.write_text("file-token\n", encoding="utf-8")
        monkeypatch.setenv("E20_TOKEN_FILE", str(path))
        monkeypatch.setenv("E20_TOKEN", "env-token")
        assert env_secret("E20_TOKEN") == "file-token"
        monkeypatch.delenv("E20_TOKEN_FILE")
        assert env_secret("E20_TOKEN") == "env-token"
        monkeypatch.delenv("E20_TOKEN")
        assert env_secret("E20_TOKEN") == ""

    def test_github_token_file_env(self, tmp_path, monkeypatch):
        from hub.config import get_github_token
        path = tmp_path / "gh"
        path.write_text("gh-file-token\n", encoding="utf-8")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.setenv("GITHUB_TOKEN_FILE", str(path))
        assert get_github_token(HubConfig()) == "gh-file-token"
        # config file: spec wins over the environment
        cfg = HubConfig(github_token=f"file:{path}")
        monkeypatch.delenv("GITHUB_TOKEN_FILE")
        assert get_github_token(cfg) == "gh-file-token"

    def test_llm_and_tmux_env_file_convention(self, tmp_path, monkeypatch):
        from hub.dashboard.server import DashboardServer
        path = tmp_path / "llm"
        path.write_text("llm-file-key", encoding="utf-8")
        monkeypatch.setenv("LLM_API_KEY_FILE", str(path))
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        assert DashboardServer._resolve_llm_key(
            HubConfig(llm_provider="openai")) == "llm-file-key"
        # provider-specific *_FILE
        monkeypatch.delenv("LLM_API_KEY_FILE")
        p2 = tmp_path / "openai"
        p2.write_text("openai-file-key", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY_FILE", str(p2))
        assert DashboardServer._resolve_llm_key(
            HubConfig(llm_provider="openai")) == "openai-file-key"
        # tmux key_env also honors <NAME>_FILE
        server = LLMServer(name="s", url="http://127.0.0.1:1/v1",
                           model="m", key_env="TMUX_E20_KEY")
        monkeypatch.setenv("TMUX_E20_KEY_FILE", str(path))
        assert resolve_key(server) == "llm-file-key"

    def test_doctor_lists_owner_names_not_values(self, tmp_path, monkeypatch,
                                                  capsys):
        from tests.test_http_hardening import _run_doctor
        token = tmp_path / "acme-token"
        token.write_text("very-secret-value\n", encoding="utf-8")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_TOKEN_FILE", raising=False)
        monkeypatch.setenv("GITHUB_TOKEN", "dummy-global")
        cfg = HubConfig(github_tokens={
            "acme": f"file:{token}",
            "globex": "env:NO_SUCH_E20_VAR",
        })
        code, out = _run_doctor(monkeypatch, tmp_path, cfg, capsys)
        assert "GitHub tokens by owner: acme" in out
        assert "very-secret-value" not in out
        assert "globex" not in out  # unresolved owner is omitted
        assert code == 0
