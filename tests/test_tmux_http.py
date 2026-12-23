"""Tmux-only HTTP server: /api/tmux, pane tail, /health and /tmux."""
import http.client
import json
import socket
import threading
import time

import hub
import hub.tmux.http as http_module
from hub.config import HubConfig


class FakeService:
    last = None

    def __init__(self, config):
        self.config = config
        self.started = False
        self.stopped = False
        self.document_calls = 0
        self.tail_calls = []
        FakeService.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def document(self):
        self.document_calls += 1
        return {"version": 1, "counts": {"rojo": 0}, "marker": "api"}

    def pane_tail(self, key):
        self.tail_calls.append(key)
        return {"key": key, "lines": ["hola", "mundo"]}


def _free_port():
    for port in range(5300, 5400):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free port in 5300-5399")


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body
    finally:
        conn.close()


def _wait_ready(port, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _headers, _body = _get(port, "/health")
            if status == 200:
                return
        except OSError:
            time.sleep(0.05)
    raise AssertionError("tmux HTTP server did not become ready")


def test_http_routes_with_fake_service(monkeypatch):
    port = _free_port()
    base_cls = http_module.http.server.ThreadingHTTPServer
    instances = []

    class RecordingServer(base_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

    monkeypatch.setattr(http_module.http.server, "ThreadingHTTPServer",
                        RecordingServer)
    monkeypatch.setattr(http_module, "TmuxService", FakeService)
    thread = threading.Thread(
        target=http_module.serve,
        args=("127.0.0.1", port, HubConfig()),
        daemon=True)
    thread.start()
    try:
        _wait_ready(port)
        service = FakeService.last
        assert service is not None and service.started is True

        status, headers, body = _get(port, "/health")
        assert status == 200
        health = json.loads(body)
        assert health == {"status": "healthy", "mode": "tmux-only",
                          "version": hub.__version__}

        status, headers, body = _get(port, "/api/tmux")
        assert status == 200
        assert "application/json" in headers["content-type"]
        assert json.loads(body)["marker"] == "api"
        assert service.document_calls == 1

        status, headers, body = _get(port, "/api/tmux/pane?key=devbox%2F%251")
        assert status == 200
        assert json.loads(body) == {"key": "devbox/%1",
                                    "lines": ["hola", "mundo"]}
        assert service.tail_calls == ["devbox/%1"]

        status, headers, body = _get(port, "/tmux")
        assert status == 200
        assert "text/html" in headers["content-type"]
        assert b"<!DOCTYPE html>" in body

        status, headers, body = _get(port, "/")
        assert status == 302
        assert headers["location"] == "/tmux"

        status, headers, body = _get(port, "/unknown")
        assert status == 404

        instances[0].shutdown()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert service.stopped is True
    finally:
        if thread.is_alive() and instances:
            instances[0].shutdown()
            thread.join(timeout=5)
