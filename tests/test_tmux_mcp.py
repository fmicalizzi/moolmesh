"""get_tmux_overview: read-only MCP tool over ~/.moolmesh/tmux.db."""
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from hub import mcp_server
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_IDLE, STATE_WAITING,
                            HostStatus, PaneRaw, Phrase, Signals)
from hub.tmux.store import TmuxStore

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SERVER_PY = _REPO_ROOT / "hub" / "mcp_server.py"


def _raw(pid="%1", *, host="devbox", session="lab", window_index=0,
         window_id="@1", pane_index=0, command="claude",
         path="/tmp/acme/widget-services", content="SECRET-SCREEN"):
    return PaneRaw(host=host, session=session, window_index=window_index,
                   window_name="work", window_id=window_id, pane_id=pid,
                   pane_index=pane_index, pid=100, command=command, path=path,
                   title="", active=True, dead=False, window_activity=900,
                   width=80, height=24, content=content)


def _signals(state, light, *, reasons, changed_at, project):
    return Signals(state=state, light=light, reasons=reasons,
                   content_hash="h", changed_at=changed_at, project=project,
                   private=False, agent=None)


@pytest.fixture
def tmux_db(tmp_path):
    db = tmp_path / "tmux.db"
    store = TmuxStore(db)
    store.save_sweep(
        [HostStatus("devbox", True, "ok", "", scanned_at=995.0),
         HostStatus("far", False, "sin conexión", "ssh timeout",
                    scanned_at=994.0)],
        [(_raw("%1"), _signals(STATE_WAITING, LIGHT_RED,
                               reasons=["pide permiso"], changed_at=970.0,
                               project="acme")),
         (_raw("%2", pane_index=1),
          _signals(STATE_ACTIVE, LIGHT_GREEN, reasons=["trabajando"],
                   changed_at=990.0, project="acme")),
         (_raw("%3", window_index=1, window_id="@2",
               path="/tmp/globex/widget-services"),
          _signals(STATE_IDLE, LIGHT_AMBER, reasons=["sin salida"],
                   changed_at=960.0, project="globex")),
         (_raw("%4", window_index=1, window_id="@2", pane_index=1),
          _signals(STATE_IDLE, LIGHT_GREY, reasons=["inactivo"],
                   changed_at=950.0, project="globex")),
         (_raw("%5", session="quiet"),
          _signals(STATE_IDLE, LIGHT_GREY, reasons=["inactivo"],
                   changed_at=940.0, project="acme"))],
        now=1000.0,
    )
    store.save_phrase("devbox/%1", Phrase(
        "Claude espera permiso", light=None, generated_at=980.0))
    store.save_phrase("devbox/%2", Phrase(
        "OpenCode trabaja en acme", light=None, generated_at=988.0))
    store.save_summary("devbox/lab/@1", Phrase(
        "acme: espera permiso", generated_at=985.0))
    store.close()
    return db


def test_overview_document_counts_signals_and_phrases(tmux_db):
    doc = mcp_server._get_tmux_overview(str(tmux_db), now=1000.0)

    assert doc["version"] == 1
    assert doc["generated_at"] == 1000.0
    assert doc["counts"] == {
        "rojo": 1, "ambar": 1, "verde": 1, "gris": 2,
        "te_necesita": 1, "para_revisar": 1, "trabajando": 1, "quietos": 4}
    assert doc["llm"] == {"servers": [], "queue": 0, "requests_per_min": 0}
    assert [h["host"] for h in doc["hosts"]] == ["devbox", "far"]

    devbox, far = doc["hosts"]
    assert far["status"] == "sin conexión" and far["sessions"] == []
    sessions = {s["name"]: s for s in devbox["sessions"]}
    assert set(sessions) == {"lab", "quiet"}

    lab = sessions["lab"]
    windows = {w["id"]: w for w in lab["windows"]}
    assert set(windows) == {"@1", "@2"}
    first = windows["@1"]
    assert first["index"] == 0 and first["name"] == "work"
    assert first["light"] == "verde" and first["activity"] == "verde"
    assert first["mute_key"] == "devbox:lab:work" and first["label"] == "work"
    assert first["needs"] == 1 and first["review"] == 0
    assert first["dots"] == ["rojo", "verde"]
    assert first["summary"] == "acme: espera permiso"
    assert first["summary_age_s"] == 15
    assert windows["@2"]["light"] == "ambar"
    assert windows["@2"]["needs"] == 0 and windows["@2"]["review"] == 1

    panes = {p["pane_id"]: p for p in first["panes"]}
    red = panes["%1"]
    assert red["key"] == "devbox/%1"
    assert red["light"] == "rojo" and red["state"] == STATE_WAITING
    assert red["activity"] == "quieto" and red["attention"] == "te_necesita"
    assert red["reason"] == "pide permiso" and red["seen"] is False
    assert red["phrase"] == "Claude espera permiso"
    assert red["phrase_age_s"] == 20
    assert red["changed_ago_s"] == 30
    assert red["reasons"] == ["pide permiso"] and red["project"] == "acme"
    green = panes["%2"]
    assert green["light"] == "verde"
    assert green["phrase"] == "OpenCode trabaja en acme"
    assert green["phrase_age_s"] == 12
    assert "SECRET-SCREEN" not in json.dumps(doc)


def test_only_attention_keeps_red_and_amber_and_prunes_empty(tmux_db):
    doc = mcp_server._get_tmux_overview(str(tmux_db), only_attention=True,
                                        now=1000.0)

    assert [h["host"] for h in doc["hosts"]] == ["devbox", "far"]
    devbox, far = doc["hosts"]
    assert far["sessions"] == []
    assert [s["name"] for s in devbox["sessions"]] == ["lab"]

    windows = devbox["sessions"][0]["windows"]
    assert [w["id"] for w in windows] == ["@1", "@2"]
    assert windows[0]["summary"] == "acme: espera permiso"
    panes = [p for w in windows for p in w["panes"]]
    assert [p["key"] for p in panes] == ["devbox/%1", "devbox/%3"]
    assert all(p["light"] in ("rojo", "ambar") for p in panes)
    assert doc["counts"] == {"rojo": 1, "ambar": 1, "verde": 0, "gris": 0}


def test_missing_database_returns_note_without_creating_it(tmp_path):
    db = tmp_path / "missing" / ".moolmesh" / "tmux.db"

    doc = mcp_server._get_tmux_overview(str(db))

    assert doc == {
        "version": 1,
        "hosts": [],
        "counts": {"rojo": 0, "ambar": 0, "verde": 0, "gris": 0},
        "note": ("tmux observer has no data yet: enable [tmux] in "
                 "config.toml or run mool tmux serve"),
    }
    assert not db.exists()
    assert not db.parent.exists()


def _load_server_with_stub(monkeypatch):
    registry = {"tools": {}, "resources": {}}

    class StubFastMCP:
        def __init__(self, name, **kwargs):
            pass

        def tool(self):
            def deco(fn):
                registry["tools"][fn.__name__] = fn
                return fn
            return deco

        def resource(self, uri):
            def deco(fn):
                registry["resources"][uri] = fn
                return fn
            return deco

        def run(self, transport=None):
            pass

    for name in ("mcp", "mcp.server", "mcp.server.fastmcp"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["mcp.server.fastmcp"].FastMCP = StubFastMCP

    spec = importlib.util.spec_from_file_location(
        "_mcp_server_tmux_test", _SERVER_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, registry["tools"]


def test_tool_is_registered_and_marks_stale_server(tmux_db, monkeypatch):
    module, tools = _load_server_with_stub(monkeypatch)
    assert "get_tmux_overview" in tools
    monkeypatch.setattr(module, "TMUX_DB", str(tmux_db))
    monkeypatch.setattr(module, "RUNNING_VERSION", "1.0.0")
    monkeypatch.setattr(module, "_installed_version", lambda: "1.0.0")
    monkeypatch.setattr(module, "_stale_logged", False)

    fresh = tools["get_tmux_overview"]()
    assert fresh["counts"]["rojo"] == 1
    assert "stale_server" not in fresh

    filtered = tools["get_tmux_overview"](only_attention=True)
    assert filtered["counts"] == {"rojo": 1, "ambar": 1, "verde": 0, "gris": 0}

    monkeypatch.setattr(module, "_installed_version", lambda: "2.0.0")
    stale = tools["get_tmux_overview"]()
    assert stale["stale_server"]["running"] == "1.0.0"
    assert stale["stale_server"]["installed"] == "2.0.0"
    assert "Restart" in stale["stale_server"]["hint"]


def test_overview_hides_shared_denylist_even_when_view_privacy_is_off(
        tmux_db, tmp_path, monkeypatch):
    import hub.config as config_module
    from hub.mcp_server import _get_tmux_overview

    deny = tmp_path / "deny.txt"
    deny.write_text("globex\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "load_config", lambda: config_module.HubConfig(
        tmux_denylist_file=str(deny), tmux_privacy="off"))
    store = TmuxStore(tmux_db)
    store.save_phrase("devbox/%3", Phrase("globex compila", generated_at=990.0))
    store.save_summary("devbox/lab/@2", Phrase("globex: compila", generated_at=990.0))
    store.close()
    doc = _get_tmux_overview(tmux_db, now=1000.0)
    panes = {p["pane_id"]: p for h in doc["hosts"] for s in h["sessions"]
             for w in s["windows"] for p in w["panes"]}
    hidden = panes["%3"]
    assert hidden["private"] is True and "globex" not in repr(hidden)
    assert panes["%1"]["private"] is False
    windows = [w for h in doc["hosts"] for s in h["sessions"] for w in s["windows"]]
    assert all("globex: compila" not in repr(w.get("summary")) for w in windows)
