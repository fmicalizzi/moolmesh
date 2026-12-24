"""End-to-end privacy: synthetic screen and LLM secrets never reach outputs."""
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import hub.cli as cli
import hub.config as config_module
import hub.mcp_server as mcp_server
import hub.tmux.service as service_module
import hub.tmux.store as store_module
import hub.tmux.agents as agents_module
from hub.config import HubConfig
from hub.tmux.http import activity_payload
from hub.tmux.model import HostStatus, PaneRaw
from hub.tmux.service import TmuxService
from hub.tmux.store import TmuxStore
from tests import test_tmux_attention_stub as attention_stub


@pytest.fixture(autouse=True)
def _attention_stub(monkeypatch):
    monkeypatch.setattr(service_module, "attention", attention_stub)

GHP = "ghp_" + ("Ab12" * 9)
SK = "sk-" + ("Ab12Cd34" * 5)
AWS_VALUE = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
AWS = f"AWS_SECRET_ACCESS_KEY={AWS_VALUE}"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuv"
SECRETS = (GHP, SK, AWS, AWS_VALUE, JWT)
PRIVATE_SCREEN = "PANTALLA-PRIVADA-SECRETA"


class FakeLLMClient:
    def __init__(self):
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        if "pantalla" in system:
            payload = {
                "frase": " ".join(SECRETS[:4]),
                "detalle": " ".join(SECRETS),
                "semaforo": "verde",
                "motivo": f"vio {GHP} y {JWT}",
                "categoria": "agente",
            }
            return json.dumps(payload), "fake"
        return "resumen " + " ".join(SECRETS), "fake"

    def status(self):
        return {"servers": [{"name": "fake", "ok": True, "inflight": 0,
                             "last_error": ""}], "requests_per_min": 0.0}


class SyncScheduler:
    def __init__(self, client, max_per_server=2, jitter=2.0):
        self.client = client

    def plan(self, items):
        return [item[0] for item in items]

    def run(self, jobs):
        return {key: fn() for key, fn in jobs}


class FakeCollector:
    def __init__(self, panes):
        self.panes = list(panes)

    def collect_local(self, host, lines):
        return HostStatus(host, True, "ok", "", scanned_at=5000.0), list(self.panes)


def _raw(pid, path, content, command="claude"):
    return PaneRaw(host="devbox", session="lab", window_index=0,
                   window_name="w", window_id="@1", pane_id=pid,
                   pane_index=int(pid[1:]), pid=100, command=command,
                   path=path, title="", active=True, dead=False,
                   window_activity=5000, width=80, height=24,
                   content=content)


def _assert_clean(payload, folder_name):
    blob = json.dumps(payload, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in blob
    assert PRIVATE_SCREEN not in blob
    assert folder_name not in blob
    return blob


def test_secrets_private_pane_and_hidden_folder_never_reach_outputs(
        tmp_path, monkeypatch, capsys):
    folder_name = f"carpeta-confidencial-{tmp_path.name}"
    folder = Path.home() / folder_name
    folder.mkdir()
    deny = tmp_path / "deny.txt"
    deny.write_text("privado-secreto\n", encoding="utf-8")
    config = HubConfig(hide_project_names=True,
                       tmux_denylist_file=str(deny))
    content = "\n".join(["$ env", GHP, SK, AWS, f"token {JWT}"])
    panes = [
        _raw("%1", str(folder), content),
        _raw("%2", str(tmp_path / "privado-secreto" / "app"),
             PRIVATE_SCREEN),
    ]
    fake_client = FakeLLMClient()
    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    monkeypatch.setattr(service_module, "llm", None)
    monkeypatch.setattr(service_module, "context", None)
    monkeypatch.setattr(service_module, "scheduler",
                        SimpleNamespace(Scheduler=SyncScheduler))
    monkeypatch.setattr(agents_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(agents_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=FakeCollector(panes),
                              llm_client=fake_client, clock=lambda: 5000.0)
        service.sweep_local()
        service.refresh_phrases()

        assert fake_client.calls
        prompts = json.dumps(fake_client.calls, ensure_ascii=False)
        for secret in SECRETS:
            assert secret not in prompts

        doc = service.document()
        _assert_clean(doc, folder_name)
        private_pane = next(
            p for p in doc["hosts"][0]["sessions"][0]["windows"][0]["panes"]
            if p["pane_id"] == "%2")
        assert private_pane["private"] is True
        assert private_pane["project"] == ""
        assert private_pane["location"] == ""

        tail = service.pane_tail("devbox/%1")
        _assert_clean(tail, folder_name)
        assert service.pane_tail("devbox/%2") == {
            "key": "devbox/%2", "private": True}

        activity = activity_payload(service, now=5000.0)
        _assert_clean(activity, folder_name)
        assert PRIVATE_SCREEN not in json.dumps(activity)

        monkeypatch.setattr(store_module, "default_db_path",
                            lambda: tmp_path / "tmux.db")
        monkeypatch.setattr(config_module, "CONFIG_PATH",
                            tmp_path / "config.toml")
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status", "--json"])
        cli.main()
        status_doc = json.loads(capsys.readouterr().out)
        _assert_clean(status_doc, folder_name)

        mcp_doc = mcp_server._get_tmux_overview(str(tmp_path / "tmux.db"))
        _assert_clean(mcp_doc, folder_name)
    finally:
        store.close()
        shutil.rmtree(folder, ignore_errors=True)
