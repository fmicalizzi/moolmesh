"""Security patch v1.37.1 (#170 items 2 and 3): no wildcard CORS, Host check,
POST-only generate-reports, and the doctor exit code."""
from __future__ import annotations

import http.client
import http.server
import json
import os
import shutil
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import hub.cli as cli
import hub.config as config_module
import hub.daemon as daemon_module
import hub.http_guard as http_guard
import hub.mcp_registry as mcp_registry
import hub.tmux.http as tmux_http
from hub.config import HubConfig, RepoConfig, load_config, save_config


def _request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def _start_dashboard(allowed_hosts=None):
    from hub.dashboard.server import DashboardServer

    srv = DashboardServer(host="127.0.0.1", port=0)
    srv.config = HubConfig(dashboard_allowed_hosts=list(allowed_hosts or []))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), srv._make_handler())
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return srv, port, httpd, thread


def _stop(httpd, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


class FakeService:
    last = None

    def __init__(self, config):
        self.config = config
        self.started = False
        self.stopped = False
        self.document_calls = 0
        FakeService.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def document(self):
        self.document_calls += 1
        return {"version": 1, "counts": {}, "marker": "api"}

    def pane_tail(self, key):
        return {"key": key, "lines": []}


def _start_tmux(monkeypatch, allowed_hosts=None):
    instances = []
    base_cls = tmux_http.http.server.ThreadingHTTPServer

    class RecordingServer(base_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

    monkeypatch.setattr(tmux_http.http.server, "ThreadingHTTPServer",
                        RecordingServer)
    monkeypatch.setattr(tmux_http, "TmuxService", FakeService)
    config = HubConfig(dashboard_allowed_hosts=list(allowed_hosts or []))
    thread = threading.Thread(
        target=tmux_http.serve, args=("127.0.0.1", 0, config), daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        if instances:
            port = instances[0].server_address[1]
            try:
                status, _h, _b = _request(port, "GET", "/health")
                if status == 200:
                    return port, thread, instances[0], FakeService.last
            except OSError:
                pass
        time.sleep(0.05)
    raise AssertionError("tmux HTTP server did not become ready")


def test_no_wildcard_cors_on_tmux_server_json(monkeypatch):
    port, thread, server, _service = _start_tmux(monkeypatch)
    try:
        for path in ("/health", "/api/tmux"):
            status, headers, _body = _request(port, "GET", path)
            assert status == 200
            assert "access-control-allow-origin" not in headers
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_no_wildcard_cors_on_dashboard_json_and_sse():
    _srv, port, httpd, thread = _start_dashboard()
    conn = None
    try:
        status, headers, _body = _request(port, "GET", "/api/stats")
        assert status == 200
        assert "access-control-allow-origin" not in headers

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/events")
        resp = conn.getresponse()
        assert resp.status == 200
        sse_headers = {k.lower(): v for k, v in resp.getheaders()}
        assert "access-control-allow-origin" not in sse_headers
        conn.close()
        conn = None
    finally:
        if conn is not None:
            conn.close()
        _stop(httpd, thread)


def test_no_wildcard_cors_on_tmux_server_json(monkeypatch):
    port, thread, server, _service = _start_tmux(monkeypatch)
    try:
        for path in ("/health", "/api/tmux"):
            status, headers, _body = _request(port, "GET", path)
            assert status == 200
            assert "access-control-allow-origin" not in headers
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_host_check_dashboard(monkeypatch):
    _srv, port, httpd, thread = _start_dashboard(
        allowed_hosts=["dash.example"])
    try:
        status, headers, body = _request(
            port, "GET", "/api/stats", headers={"Host": "evil.example"})
        assert status == 421
        assert json.loads(body)["ok"] is False
        assert "access-control-allow-origin" not in headers

        for host in ("localhost:5200", "127.0.0.1:5200", "dash.example"):
            status, _headers, _body = _request(
                port, "GET", "/api/stats", headers={"Host": host})
            assert status == 200, host

        status, _h, _b = _request(
            port, "GET", "/api/events", headers={"Host": "evil.example"})
        assert status == 421
    finally:
        _stop(httpd, thread)


def test_host_check_tmux_and_warning_once(monkeypatch):
    http_guard._warned_hosts.clear()
    warnings = []
    monkeypatch.setattr(http_guard.log, "warning",
                        lambda *a, **k: warnings.append(a))
    port, thread, server, service = _start_tmux(
        monkeypatch, allowed_hosts=["tmux.example"])
    try:
        status, _headers, body = _request(
            port, "GET", "/health", headers={"Host": "evil.example"})
        assert status == 421
        assert json.loads(body)["ok"] is False
        status, _headers, _body = _request(
            port, "GET", "/health", headers={"Host": "evil.example"})
        assert status == 421
        assert len(warnings) == 1

        for host in ("localhost:5201", "127.0.0.1:5201", "tmux.example"):
            status, _headers, _body = _request(
                port, "GET", "/health", headers={"Host": host})
            assert status == 200, host

        status, _h, _b = _request(
            port, "POST", "/api/tmux/seen", body=b'{"keys": ["devbox/%1"]}',
            headers={"Content-Type": "application/json",
                     "Host": "evil.example"})
        assert status == 421
        assert service.started is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_guard_host_allowed_matrix():
    assert http_guard.host_allowed("localhost", "127.0.0.1", [])
    assert http_guard.host_allowed("LOCALHOST:5200", "", [])
    assert http_guard.host_allowed("127.0.0.1:5200", "", [])
    assert http_guard.host_allowed("[::1]:5200", "", [])
    assert http_guard.host_allowed("::1", "", [])
    assert http_guard.host_allowed("myhost.example:9", "127.0.0.1",
                                   ["MYHOST.EXAMPLE"])
    assert http_guard.host_allowed("box.lan", "box.lan", [])
    assert http_guard.host_allowed(socket.gethostname(), "127.0.0.1", [])
    assert not http_guard.host_allowed("", "127.0.0.1", [])
    assert not http_guard.host_allowed(None, "127.0.0.1", [])
    assert not http_guard.host_allowed("evil.example", "127.0.0.1", [])
    assert not http_guard.host_allowed("evil.example", "0.0.0.0", [])


def test_generate_reports_get_is_405_and_post_generates(monkeypatch):
    import hub.batch_reporter as batch_reporter

    calls = []

    def fake_generate_report(output_dir=None):
        calls.append(output_dir)
        return [{"files": 2, "skipped": False}]

    monkeypatch.setattr(batch_reporter, "generate_report", fake_generate_report)
    srv, port, httpd, thread = _start_dashboard()
    try:
        status, headers, _body = _request(
            port, "GET", "/api/generate-reports")
        assert status == 405
        assert "access-control-allow-origin" not in headers
        assert calls == []

        status, headers, body = _request(
            port, "POST", "/api/generate-reports", body=b"{}",
            headers={"Content-Type": "application/json"})
        assert status == 200
        assert "access-control-allow-origin" not in headers
        assert json.loads(body)["status"] == "started"

        deadline = time.time() + 5
        while time.time() < deadline and getattr(
                srv, "_last_report", {}).get("status") != "done":
            time.sleep(0.02)
        assert srv._last_report["status"] == "done"
        assert len(calls) == 1
        assert srv._last_report["projects"] == 1
        assert srv._last_report["total_files"] == 2
    finally:
        _stop(httpd, thread)


def test_config_dashboard_allowed_hosts_roundtrip(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    assert "dashboard" not in config_module._serialize_toml(HubConfig())
    cfg = HubConfig(dashboard_allowed_hosts=["dash.example", "box.lan:8443"])
    save_config(cfg)
    text = path.read_text(encoding="utf-8")
    assert "[dashboard]" in text
    assert 'allowed_hosts = ["dash.example", "box.lan:8443"]' in text
    loaded = load_config()
    assert loaded.dashboard_allowed_hosts == ["dash.example", "box.lan:8443"]


def _doctor_stubs(monkeypatch, tmp_path, config):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(config_module, "load_config", lambda: config)

    class FakeSocket:
        def __init__(self, *a, **k):
            pass

        def bind(self, addr):
            pass

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", lambda *a, **k: FakeSocket())
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(
        total=100 * 1024 ** 3, used=50 * 1024 ** 3, free=50 * 1024 ** 3))
    monkeypatch.setattr(daemon_module, "read_pid", lambda: None)
    monkeypatch.setattr(cli, "_autostart_summary", lambda: None)
    monkeypatch.setattr(cli, "_doctor_freshness", lambda running: None)
    monkeypatch.setattr(mcp_registry, "run_dir", lambda: tmp_path / "run")


def _run_doctor(monkeypatch, tmp_path, config, capsys):
    _doctor_stubs(monkeypatch, tmp_path, config)
    monkeypatch.setattr(cli.sys, "argv", ["mool", "doctor"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    out = capsys.readouterr().out
    return exc.value.code, out


def test_doctor_exits_1_on_forced_failure(monkeypatch, tmp_path, capsys):
    config = HubConfig(repos=[RepoConfig(
        path=str(tmp_path / "missing"), remote_url="github.com/acme/widgets",
        owner="acme", repo="widgets", added_at="")])
    code, out = _run_doctor(monkeypatch, tmp_path, config, capsys)
    assert code == 1
    assert "1 failed" in out


def test_doctor_exits_0_when_all_checks_pass(monkeypatch, tmp_path, capsys):
    code, out = _run_doctor(monkeypatch, tmp_path, HubConfig(), capsys)
    assert code == 0
    assert "All checks passed." in out


def test_doctor_exits_0_with_only_mcp_warnings(monkeypatch, tmp_path, capsys):
    run = tmp_path / "run"
    run.mkdir()
    (run / f"mcp-{os.getpid()}.json").write_text(json.dumps({
        "pid": os.getpid(), "ppid": os.getppid(), "version": "0.0.1",
        "started_at": datetime.now(timezone.utc).isoformat(),
    }), encoding="utf-8")
    code, out = _run_doctor(monkeypatch, tmp_path, HubConfig(), capsys)
    assert code == 0
    assert "running old code" in out
    assert "All checks passed." in out
