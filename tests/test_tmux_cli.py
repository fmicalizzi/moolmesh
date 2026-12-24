"""CLI `mool tmux status`: text and JSON from a snapshot, or one-shot sweep."""
import json
import sys
import time

import pytest

import hub.cli as cli
import hub.config as config_module
import hub.tmux.store as store_module
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_RED,
                            STATE_ACTIVE, STATE_IDLE, STATE_WAITING,
                            HostStatus, PaneRaw, Phrase, Signals)
from hub.tmux.store import TmuxStore
from tests import test_tmux_attention_stub as attention_stub


@pytest.fixture(autouse=True)
def _attention_stub(monkeypatch):
    monkeypatch.setitem(sys.modules, "hub.tmux.attention", attention_stub)


def _raw(pid="%1", host="devbox", session="lab", widx=0, pidx=0,
         command="claude", path="/tmp/acme/widget-services"):
    return PaneRaw(host=host, session=session, window_index=widx,
                   window_name="w", window_id="@1", pane_id=pid,
                   pane_index=pidx, pid=1, command=command, path=path,
                   title="", active=True, dead=False, window_activity=1000,
                   width=80, height=24, content="")


def _sig(state, light, reasons, changed_at, project="widget-services"):
    return Signals(state=state, light=light, reasons=reasons,
                   content_hash="h", changed_at=changed_at, project=project)


def _setup_db(tmp_path, monkeypatch):
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    config_path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    now = time.time()
    store = TmuxStore(db)
    store.save_sweep(
        [HostStatus("devbox", True, "ok", "", scanned_at=now),
         HostStatus("far", False, "sin conexión", "timeout", scanned_at=now)],
        [(_raw("%1"), _sig(STATE_WAITING, LIGHT_RED, ["pide permiso"],
                           now - 30, "acme")),
         (_raw("%2", pidx=1), _sig(STATE_ACTIVE, LIGHT_GREEN, ["trabajando"],
                                   now - 5))], now=now)
    store.save_phrase("devbox/%1", Phrase("revisando permiso",
                                          light=LIGHT_AMBER,
                                          generated_at=now))
    store.save_summary("devbox/lab/@1", Phrase("resumen ventana",
                                               generated_at=now))
    store.close()
    return db


def test_tmux_status_text(tmp_path, monkeypatch, capsys):
    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status"])
    cli.main()
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert "far: sin conexión timeout" in lines
    pane_line = next(line for line in lines if "lab:0.0" in line)
    assert "🔴" in pane_line and "ESPERA" in pane_line
    assert "claude" in pane_line and "[acme]" in pane_line
    assert "revisando permiso" in pane_line
    # programmatic red stays red even with an amber phrase
    assert "rojo" in pane_line
    second = next(line for line in lines if "lab:0.1" in line)
    assert "🟢" in second and "ACTIVO" in second
    assert "[widget-services]" in second and "trabajando" in second
    window_line = next(line for line in lines if line.startswith("ventana "))
    assert "actividad: verde" in window_line
    assert "🔴 1 🟡 0" in window_line
    assert lines[-1] == (
        "te_necesita: 1  para_revisar: 0  trabajando: 1  quietos: 1")


def test_tmux_status_json(tmp_path, monkeypatch, capsys):
    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status", "--json"])
    cli.main()
    doc = json.loads(capsys.readouterr().out)
    assert doc["version"] == 1
    assert doc["counts"] == {
        "rojo": 1, "ambar": 0, "verde": 1, "gris": 0,
        "te_necesita": 1, "para_revisar": 0, "trabajando": 1, "quietos": 1}
    devbox = next(h for h in doc["hosts"] if h["host"] == "devbox")
    far = next(h for h in doc["hosts"] if h["host"] == "far")
    assert far["status"] == "sin conexión" and far["error"] == "timeout"
    window = devbox["sessions"][0]["windows"][0]
    assert window["activity"] == "verde" and window["light"] == "verde"
    assert window["needs"] == 1 and window["review"] == 0
    assert window["dots"] == ["rojo", "verde"]
    assert window["mute_key"] == "devbox:lab:w" and window["muted"] is False
    panes = window["panes"]
    first = next(p for p in panes if p["key"] == "devbox/%1")
    assert first["light"] == "rojo" and first["state"] == STATE_WAITING
    assert first["phrase"] == "revisando permiso"
    assert first["activity"] == "quieto"
    assert first["attention"] == "te_necesita"
    assert first["reason"] == "pide permiso"
    assert first["seen"] is False and first["finished_ago_s"] is None
    assert first["agent"] is None and first["private"] is False


def test_tmux_status_one_shot_sweep_does_not_write_db(tmp_path, monkeypatch,
                                                     capsys):
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)

    calls = {}
    import hub.tmux.agents as agents_module
    import hub.tmux.collector as collector_module

    def fake_collect(host, lines=300, runner=None):
        calls["host"] = host
        calls["lines"] = lines
        return (HostStatus(host, True, "ok", "", scanned_at=time.time()),
                [_raw("%9", host=host, command="bash",
                      path="/tmp/globex/widget-services")])

    monkeypatch.setattr(collector_module, "collect_local", fake_collect)
    monkeypatch.setattr(agents_module, "load_claude_sessions",
                        lambda directory: {})
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status"])
    cli.main()
    out = capsys.readouterr().out
    assert not db.exists()
    assert "lab:0.0" in out and "bash" in out and "[widget-services]" in out
    assert "gris" in out and "quietos: 1" in out


def test_tmux_status_without_tmux_exits_zero(tmp_path, monkeypatch, capsys):
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    import hub.tmux.agents as agents_module
    import hub.tmux.collector as collector_module

    monkeypatch.setattr(
        collector_module, "collect_local",
        lambda host, **kw: (HostStatus(host, True, "sin tmux",
                                       scanned_at=time.time()), []))
    monkeypatch.setattr(agents_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "status"])
    cli.main()
    out = capsys.readouterr().out
    assert "sin tmux" in out
    assert ("te_necesita: 0  para_revisar: 0  trabajando: 0  quietos: 0"
            in out)
    assert not db.exists()


def test_tmux_serve_defaults_to_loopback_host(monkeypatch):
    import hub.tmux.http as http_module

    captured = {}
    monkeypatch.setattr(http_module, "serve",
                        lambda host, port, config: captured.update(
                            host=host, port=port))
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "serve"])
    cli.main()
    assert captured == {"host": "127.0.0.1", "port": 5201}
