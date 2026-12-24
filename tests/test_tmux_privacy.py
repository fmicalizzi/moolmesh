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


class _NamesLLMClient:
    def __init__(self):
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        if "pantalla" in system:
            return json.dumps({
                "frase": "Trabaja en ACME-BILLING y globex",
                "detalle": "detalle acme-billing globex",
                "categoria": "agente",
            }), "fake"
        return "resumen acme-billing y globex", "fake"

    def status(self):
        return {"servers": [{"name": "fake", "ok": True, "inflight": 0,
                             "last_error": ""}], "requests_per_min": 0.0}


def test_hide_project_names_end_to_end_and_served_keys(tmp_path, monkeypatch,
                                                        capsys):
    names = ("acme-billing", "globex")
    deny = tmp_path / "deny.txt"
    deny.write_text("", encoding="utf-8")
    config = HubConfig(hide_project_names=True,
                       tmux_denylist_file=str(deny))
    home = Path.home()
    panes = [
        PaneRaw(host="devbox", session="lab", window_index=0,
                window_name="acme-billing", window_id="@1", pane_id="%1",
                pane_index=0, pid=100, command="claude",
                path=str(home / "acme-billing"), title="", active=True,
                dead=False, window_activity=5000, width=80, height=24,
                content="pantalla uno"),
        PaneRaw(host="devbox", session="lab", window_index=1,
                window_name="globex", window_id="@2", pane_id="%2",
                pane_index=0, pid=101, command="claude",
                path=str(home / "globex"), title="", active=True,
                dead=False, window_activity=5000, width=80, height=24,
                content="pantalla dos"),
    ]
    client = _NamesLLMClient()
    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(service_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    monkeypatch.setattr(service_module, "last_event_times",
                        lambda ids, path: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    monkeypatch.setattr(service_module, "llm", None)
    monkeypatch.setattr(service_module, "context", None)
    monkeypatch.setattr(service_module, "scheduler",
                        SimpleNamespace(Scheduler=SyncScheduler))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=FakeCollector(panes),
                              llm_client=client, clock=lambda: 5000.0)
        service.sweep_local()
        service.refresh_phrases()
        prompts = json.dumps(client.calls, ensure_ascii=False).lower()
        for name in names:
            assert name not in prompts

        doc = service.document()
        doc_raw = json.dumps(doc, ensure_ascii=False).lower()
        for name in names:
            assert name not in doc_raw
        windows = doc["hosts"][0]["sessions"][0]["windows"]
        assert len(windows) == 2
        for window in windows:
            assert window["name"] == window["label"]
            assert window["name"].startswith("hidden:")
            assert window["mute_key"].split(":", 2)[2].startswith("#")
        served_acme = windows[0]["mute_key"]
        served_globex = windows[1]["mute_key"]

        activity = activity_payload(service, now=5000.0)
        activity_raw = json.dumps(activity, ensure_ascii=False).lower()
        for name in names:
            assert name not in activity_raw
        assert activity["feed"] and activity["last"] is not None

        config_path = tmp_path / "config.toml"
        config_path.write_text(
            "[workspace]\nhide_project_names = true\n", encoding="utf-8")
        monkeypatch.setattr(store_module, "default_db_path",
                            lambda: tmp_path / "tmux.db")
        monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status", "--json"])
        cli.main()
        status_raw = capsys.readouterr().out.lower()
        for name in names:
            assert name not in status_raw

        mcp_doc = mcp_server._get_tmux_overview(str(tmp_path / "tmux.db"))
        mcp_raw = json.dumps(mcp_doc, ensure_ascii=False).lower()
        for name in names:
            assert name not in mcp_raw

        assert service.set_muted(served_acme, True) is True
        assert store.load_muted() == {"devbox:lab:acme-billing"}
        assert service.set_muted(served_acme, False) is True
        assert store.load_muted() == set()

        assert service.set_order("devbox", "lab",
                                 [served_globex, served_acme]) is True
        assert store.load_orders()["devbox:lab"] == [
            "devbox:lab:globex", "devbox:lab:acme-billing"]
        reordered = service.document()
        order_windows = reordered["hosts"][0]["sessions"][0]["windows"]
        assert [w["mute_key"] for w in order_windows] == [
            served_globex, served_acme]
        raw_ordered = json.dumps(reordered, ensure_ascii=False).lower()
        for name in names:
            assert name not in raw_ordered
    finally:
        store.close()
