"""`mool status` and `mool doctor` use the daemon's real port and check /health.pid."""

from __future__ import annotations

import json
import shutil
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import hub.cli as cli
import hub.config as config_mod
import hub.daemon as daemon
import hub.mcp_registry as mcp_registry
from hub.config import HubConfig


def _start_fake_daemon(monkeypatch, tmp_path, pid: int, port: int):
    """Exercise the real daemon start path (Windows branch) with a fake Popen."""
    monkeypatch.setattr(daemon, "_IS_WINDOWS", True)
    monkeypatch.setattr(daemon, "_is_supervised", lambda: False)
    monkeypatch.setattr(daemon, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(daemon, "PID_FILE", tmp_path / "moolmesh.pid")
    monkeypatch.setattr(daemon, "LOG_FILE", tmp_path / "daemon.log")
    monkeypatch.setattr(daemon, "ENDPOINT_FILE", tmp_path / "daemon.endpoint.json",
                        raising=False)
    monkeypatch.setattr(daemon, "_pid_alive", lambda p: p == pid)
    fake = MagicMock()
    fake.pid = pid
    with monkeypatch.context() as m:
        m.setattr(daemon.subprocess, "Popen", lambda *a, **k: fake)
        daemon.daemonize("localhost", port, None, None)


class _HealthResp:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def _patch_status_environment(monkeypatch):
    monkeypatch.setattr(cli, "_autostart_summary", lambda: None)
    monkeypatch.setattr(config_mod, "load_config",
                        lambda: SimpleNamespace(repos=[], hide_project_names=False))


def test_status_probes_real_daemon_port(monkeypatch, tmp_path, capsys):
    _start_fake_daemon(monkeypatch, tmp_path, pid=2992748, port=5203)
    _patch_status_environment(monkeypatch)
    seen = []

    def fake_urlopen(url, timeout=2):
        seen.append(url)
        return _HealthResp({"status": "healthy", "pid": 2992748,
                            "events_count": 42, "version": "9.9.9",
                            "watchers": {}})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    code = cli._print_daemon_status()
    out = capsys.readouterr().out
    assert code == 0
    assert len(seen) == 1 and ":5203/health" in seen[0]
    assert "Port:   5203" in out
    assert "Events: 42" in out


def test_status_does_not_mix_health_from_another_pid(monkeypatch, tmp_path, capsys):
    _start_fake_daemon(monkeypatch, tmp_path, pid=2992748, port=5203)
    _patch_status_environment(monkeypatch)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout=2: _HealthResp({
            "status": "healthy", "pid": 3339891,
            "events_count": 10785, "version": "1.39.0", "watchers": {},
        }),
    )
    cli._print_daemon_status()
    out = capsys.readouterr().out
    assert "Port:   5203" in out
    assert "10,785" not in out
    assert "3339891" in out


def _doctor_env(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(config_mod, "load_config", lambda: HubConfig())

    class BusySocket:
        def __init__(self, *a, **k):
            pass

        def bind(self, addr):
            raise OSError("address already in use")

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", lambda *a, **k: BusySocket())
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(
        total=100 * 1024 ** 3, used=50 * 1024 ** 3, free=50 * 1024 ** 3))
    monkeypatch.setattr(config_mod, "get_github_token", lambda config: None)
    monkeypatch.setattr(cli, "_autostart_summary", lambda: None)
    monkeypatch.setattr(cli, "_doctor_freshness", lambda running: None)
    monkeypatch.setattr(mcp_registry, "run_dir", lambda: tmp_path / "run")
    return home


def _run_doctor(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["mool", "doctor"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code, capsys.readouterr().out


def test_doctor_checks_real_daemon_port_and_matching_pid(monkeypatch, tmp_path, capsys):
    _start_fake_daemon(monkeypatch, tmp_path, pid=4242, port=5203)
    _doctor_env(monkeypatch, tmp_path)
    seen = []

    def fake_health(host, port):
        seen.append(port)
        return {"status": "healthy", "pid": 4242, "events_count": 1,
                "version": "9.9.9", "watchers": {}}

    monkeypatch.setattr(daemon, "_fetch_health", fake_health)
    code, out = _run_doctor(monkeypatch, capsys)
    assert seen == [5203]
    assert code == 0
    assert "Port 5203: in use by MoolMesh daemon (PID 4242)" in out
    assert "Port 5200" not in out


def test_doctor_rejects_health_pid_that_differs_from_pidfile(
        monkeypatch, tmp_path, capsys):
    _start_fake_daemon(monkeypatch, tmp_path, pid=4242, port=5203)
    _doctor_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        daemon, "_fetch_health",
        lambda host, port: {"status": "healthy", "pid": 9999,
                            "events_count": 1, "version": "9.9.9",
                            "watchers": {}},
    )
    code, out = _run_doctor(monkeypatch, capsys)
    assert code == 1
    assert "Port 5203" in out
    assert "9999" in out
    assert "4242" in out
    assert "in use by MoolMesh daemon (PID 4242)" not in out
