"""TmuxService with the real context, llm and scheduler modules (only the
collector and the HTTP transport are fake): catches interface drift between
the pieces that the unit tests' fakes cannot see."""
import json

import pytest

from hub.config import HubConfig
from hub.tmux import service as service_module
from hub.tmux.llm import LLMServer, QwenClient
from hub.tmux.model import PaneRaw
from hub.tmux.service import TmuxService
from hub.tmux.store import TmuxStore



class _Collector:
    def __init__(self, panes):
        self.panes = panes

    def collect_local(self, host, lines=300):
        from hub.tmux.model import HostStatus
        return HostStatus(host, True, "ok"), list(self.panes)

    def collect_remote(self, host, lines=300, ssh_options=None):
        from hub.tmux.model import HostStatus
        return HostStatus(host, False, "sin conexión", "timeout"), []


def _pane(pid, content):
    pane = PaneRaw(host="devbox", session="lab", window_index=1, window_name="acme",
                   window_id="@1", pane_id=pid, pane_index=int(pid[1:]), pid=1,
                   command="bash", path="/Users/u/work/acme", title="", active=True,
                   dead=False, window_activity=0, width=80, height=24, content=content)
    pane.procs = ["bash", "python"]
    return pane


def test_phrases_and_summary_with_real_modules(tmp_path, monkeypatch):
    calls = []

    def transport(url, headers, body, timeout):
        payload = json.loads(body)
        calls.append(payload["messages"][0]["content"][:20])
        if "pantalla" in payload["messages"][0]["content"]:
            text = '{"frase": "shell lista en acme", "semaforo": "gris", "motivo": ""}'
        else:
            text = json.dumps({
                "resumen": "acme: dos shells listas",
                "vinetas": [{"pane": 0, "texto": "shell lista en acme"}],
                "completo": "acme: dos shells listas en la ventana",
            })
        return 200, json.dumps({"choices": [{"message": {"content": text}}]}).encode()

    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    client = QwenClient([LLMServer("a", "https://a.example/v1", "m", "", "")],
                        transport=transport)
    config = HubConfig()
    config.tmux_denylist_file = ""
    svc = TmuxService(config, TmuxStore(tmp_path / "tmux.db"), local_host="devbox",
                      collector=_Collector([_pane("%1", "$ ls\nREADME"), _pane("%2", "$ pwd")]),
                      llm_client=client)
    svc._scheduler = None
    svc.sweep_local()
    svc.refresh_phrases()
    doc = svc.document()
    panes = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"]
    assert [p["phrase"] for p in panes] == ["shell lista en acme"] * 2
    assert doc["hosts"][0]["sessions"][0]["windows"][0]["summary"] == "acme: dos shells listas"
    # Unchanged screens are not asked again.
    n = len(calls)
    svc.sweep_local()
    svc.refresh_phrases()
    assert len(calls) == n
