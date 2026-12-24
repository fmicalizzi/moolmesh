"""Tmux-only HTTP server: /api/tmux, pane tail, /health, /tmux and writes."""
import http.client
import http.server
import json
import socket
import threading
import time
from types import SimpleNamespace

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


class FakeWriteService(FakeService):
    def __init__(self, config):
        super().__init__(config)
        self.seen_calls = []
        self.window_seen_calls = []
        self.mute_calls = []
        self.muted = set()
        self.orders = {}
        self.order_calls = []

    def muted_keys(self):
        return set(self.muted)

    def mark_seen(self, keys):
        self.seen_calls.append(list(keys))
        return len(keys)

    def mark_window_seen(self, key):
        self.window_seen_calls.append(key)
        return 2 if key == "devbox:lab:w" else 0

    def set_muted(self, key, muted):
        self.mute_calls.append((key, muted))
        if (not isinstance(key, str) or len(key.split(":", 2)) != 3
                or "/" in key):
            return False
        if muted:
            self.muted.add(key)
        else:
            self.muted.discard(key)
        return True

    def set_order(self, host, session, keys):
        scope = f"{host}:{session}"
        prefix = scope + ":"
        if not isinstance(keys, list) or any(
                not isinstance(key, str) or not key.startswith(prefix)
                for key in keys):
            return False
        if len(set(keys)) != len(keys):
            return False
        self.order_calls.append(("set", scope, list(keys)))
        self.orders[scope] = list(keys)
        return True

    def reset_order(self, host, session):
        scope = f"{host}:{session}"
        self.order_calls.append(("reset", scope))
        self.orders.pop(scope, None)
        return True


def _request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def _start_write_server(monkeypatch):
    port = _free_port()
    base_cls = http_module.http.server.ThreadingHTTPServer
    instances = []

    class RecordingServer(base_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

    monkeypatch.setattr(http_module.http.server, "ThreadingHTTPServer",
                        RecordingServer)
    monkeypatch.setattr(http_module, "TmuxService", FakeWriteService)
    thread = threading.Thread(
        target=http_module.serve,
        args=("127.0.0.1", port, HubConfig()),
        daemon=True)
    thread.start()
    _wait_ready(port)
    return port, thread, instances[0], FakeWriteService.last


def test_http_write_endpoints_validate_origin_body_and_mutate(monkeypatch):
    port, thread, server, service = _start_write_server(monkeypatch)
    try:
        body = json.dumps({"keys": ["devbox/%1", "devbox/%2"]}).encode()
        status, headers, raw = _request(
            port, "POST", "/api/tmux/seen", body,
            {"Content-Type": "application/json"})
        assert status == 200
        assert json.loads(raw) == {"ok": True, "marked": 2}
        assert "access-control-allow-origin" not in headers
        assert service.seen_calls == [["devbox/%1", "devbox/%2"]]

        origin = f"http://127.0.0.1:{port}"
        yes = json.dumps({"keys": ["devbox/%1"]}).encode()
        status, headers, raw = _request(
            port, "POST", "/api/tmux/seen", yes,
            {"Content-Type": "application/json; charset=utf-8",
             "Origin": origin})
        assert status == 200 and "access-control-allow-origin" not in headers

        status, headers, raw = _request(
            port, "POST", "/api/tmux/seen", yes,
            {"Content-Type": "application/json",
             "Origin": "http://evil.example"})
        assert status == 403
        assert "access-control-allow-origin" not in headers

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", yes,
            {"Content-Type": "text/plain"})
        assert status == 415

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", b"{not json",
            {"Content-Type": "application/json"})
        assert status == 400

        huge = json.dumps({"keys": ["x" * (17 * 1024)]}).encode()
        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", huge,
            {"Content-Type": "application/json"})
        assert status == 400

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", b'["devbox/%1"]',
            {"Content-Type": "application/json"})
        assert status == 400

        window = json.dumps({"window": "devbox:lab:w"}).encode()
        status, _, raw = _request(
            port, "POST", "/api/tmux/seen", window,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True, "marked": 2}
        assert service.window_seen_calls == ["devbox:lab:w"]

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", b"{}",
            {"Content-Type": "application/json"})
        assert status == 400

        mute = json.dumps({"key": "devbox:lab:w", "muted": True}).encode()
        status, headers, raw = _request(
            port, "POST", "/api/tmux/mute", mute,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True, "muted": True}
        assert "access-control-allow-origin" not in headers
        assert service.mute_calls == [("devbox:lab:w", True)]
        unmute = json.dumps({"key": "devbox:lab:w", "muted": False}).encode()
        status, _, raw = _request(
            port, "POST", "/api/tmux/mute", unmute,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True, "muted": False}

        bad_key = json.dumps({"key": "devbox/%1", "muted": True}).encode()
        status, _, _ = _request(
            port, "POST", "/api/tmux/mute", bad_key,
            {"Content-Type": "application/json"})
        assert status == 400
        bad_muted = json.dumps({"key": "devbox:lab:w", "muted": "yes"}).encode()
        status, _, _ = _request(
            port, "POST", "/api/tmux/mute", bad_muted,
            {"Content-Type": "application/json"})
        assert status == 400

        order_body = json.dumps({
            "host": "devbox", "session": "lab",
            "order": ["devbox:lab:w2", "devbox:lab:w1"]}).encode()
        status, headers, raw = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True}
        assert "access-control-allow-origin" not in headers
        assert service.orders == {
            "devbox:lab": ["devbox:lab:w2", "devbox:lab:w1"]}
        reset_body = json.dumps({
            "host": "devbox", "session": "lab", "reset": True}).encode()
        status, _, raw = _request(
            port, "POST", "/api/tmux/order", reset_body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True}
        assert "devbox:lab" not in service.orders

        for bad in (
                {"host": "devbox", "session": "lab"},
                {"host": "devbox", "session": "lab", "order": "nope"},
                {"host": "devbox", "session": "lab",
                 "order": ["other:lab:w1"]},
                {"session": "lab", "order": []}):
            status, _, _ = _request(
                port, "POST", "/api/tmux/order", json.dumps(bad).encode(),
                {"Content-Type": "application/json"})
            assert status == 400
        status, _, _ = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "application/json",
             "Origin": "http://evil.example"})
        assert status == 403
        status, _, _ = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "text/plain"})
        assert status == 415

        status, _, _ = _request(port, "GET", "/api/tmux/seen")
        assert status == 404
        status, _, _ = _request(
            port, "OPTIONS", "/api/tmux/seen",
            headers={"Origin": origin})
        assert status != 200
        status, _, _ = _request(
            port, "POST", "/api/tmux/other", b"{}",
            {"Content-Type": "application/json"})
        assert status == 404
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _start_dashboard_handler(tmux_service):
    from hub.dashboard.server import DashboardServer

    handler = DashboardServer._make_handler(
        SimpleNamespace(tmux_service=tmux_service))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return port, thread, server


def test_dashboard_post_tmux_routes_404_when_disabled():
    port, thread, server = _start_dashboard_handler(None)
    try:
        body = b'{"keys": ["devbox/%1"]}'
        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", body,
            {"Content-Type": "application/json"})
        assert status == 404
        status, _, _ = _request(
            port, "POST", "/api/tmux/order",
            b'{"host": "devbox", "session": "lab", "order": []}',
            {"Content-Type": "application/json"})
        assert status == 404
        status, _, _ = _request(port, "GET", "/api/tmux")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_dashboard_post_tmux_routes_with_service_and_no_cors():
    service = FakeWriteService(HubConfig())
    port, thread, server = _start_dashboard_handler(service)
    try:
        body = b'{"keys": ["devbox/%1"]}'
        status, headers, raw = _request(
            port, "POST", "/api/tmux/seen", body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True, "marked": 1}
        assert "access-control-allow-origin" not in headers
        assert service.seen_calls == [["devbox/%1"]]

        body = b'{"key": "devbox:lab:w", "muted": true}'
        status, headers, raw = _request(
            port, "POST", "/api/tmux/mute", body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True, "muted": True}
        assert service.muted == {"devbox:lab:w"}
        assert "access-control-allow-origin" not in headers

        order_body = json.dumps({
            "host": "devbox", "session": "lab",
            "order": ["devbox:lab:w1"]}).encode()
        status, headers, raw = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True}
        assert service.orders == {"devbox:lab": ["devbox:lab:w1"]}
        assert "access-control-allow-origin" not in headers
        reset_body = json.dumps({
            "host": "devbox", "session": "lab", "reset": True}).encode()
        status, _, raw = _request(
            port, "POST", "/api/tmux/order", reset_body,
            {"Content-Type": "application/json"})
        assert status == 200 and json.loads(raw) == {"ok": True}
        assert service.orders == {}
        status, _, _ = _request(
            port, "POST", "/api/tmux/order", b'{"host": "devbox"}',
            {"Content-Type": "application/json"})
        assert status == 400
        status, _, _ = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "application/json",
             "Origin": "http://evil.example"})
        assert status == 403
        status, _, _ = _request(
            port, "POST", "/api/tmux/order", order_body,
            {"Content-Type": "text/plain"})
        assert status == 415

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", body,
            {"Content-Type": "application/json",
             "Origin": "http://evil.example"})
        assert status == 403

        status, _, _ = _request(
            port, "POST", "/api/tmux/seen", b"{bad",
            {"Content-Type": "application/json"})
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
