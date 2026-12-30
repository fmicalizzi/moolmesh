"""Local Qwen provider: failover rules, concurrency, diagnostics and privacy."""
from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hub.config import HubConfig
from hub.integrations import (LocalLLMClient, LocalLLMError, build_llm_client,
                              create_llm_client)
from hub.llm_servers import LLMServer


class _StubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


class _Stub:
    def __init__(self, responses):
        self.responses = list(responses)
        self.hits = []
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.url = ""

    def response_for(self, index):
        if index < len(self.responses):
            return self.responses[index]
        return self.responses[-1]


class _Handler(BaseHTTPRequestHandler):
    stub: _Stub

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        stub = self.stub
        with stub.lock:
            index = len(stub.hits)
            stub.hits.append({
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": parsed,
            })
            stub.active += 1
            stub.max_active = max(stub.max_active, stub.active)
            spec = stub.response_for(index)
        try:
            action = spec.get("action")
            if action == "close":
                self.close_connection = True
                try:
                    self.connection.close()
                except OSError:
                    pass
                return
            if action == "sleep":
                time.sleep(float(spec.get("seconds", 0.2)))
            status = int(spec.get("status", 200))
            if "body" in spec:
                payload = spec["body"]
                if isinstance(payload, (bytes, bytearray)):
                    raw_out = bytes(payload)
                else:
                    raw_out = json.dumps(payload).encode("utf-8")
            else:
                raw_out = json.dumps({
                    "choices": [{"message": {
                        "content": spec.get("content", "ok")}}],
                }).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw_out)))
                self.end_headers()
                self.wfile.write(raw_out)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
        finally:
            with stub.lock:
                stub.active -= 1


@contextmanager
def stub_llm(responses):
    stub = _Stub(responses)
    handler = type("Handler", (_Handler,), {"stub": stub})
    httpd = _StubServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    stub.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    try:
        yield stub
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def _ok(content="ok"):
    return {"status": 200, "content": content}


def _server(name, url, model="model-a", **kwargs):
    return LLMServer(name=name, url=url, model=model, **kwargs)


def _messages():
    return [{"role": "user", "content": "hola"}]


@pytest.mark.parametrize("failure", [
    {"action": "close"},
    {"status": 502, "content": "bad gateway"},
    {"status": 503, "content": "down"},
])
def test_failover_on_network_000_502_503(failure):
    with stub_llm([failure]) as primary, stub_llm([_ok("backup-ok")]) as backup:
        client = LocalLLMClient([
            _server("primary", primary.url),
            _server("backup", backup.url, model="model-b"),
        ])
        text, server = client.chat_with_server(_messages())
    assert text == "backup-ok"
    assert server == "backup"
    assert len(primary.hits) == 1 and len(backup.hits) == 1
    assert client.last_server == "backup"
    assert client.last_error.startswith("primary: ")
    status = client.status()
    assert status["servers"][0]["ok"] is False
    assert status["servers"][1]["ok"] is True
    assert status["last_server"] == "backup"


def test_failover_on_timeout_and_uses_backup_model():
    with stub_llm([
        {"action": "sleep", "seconds": 0.5, "content": "late"},
    ]) as primary, stub_llm([_ok("backup-ok")]) as backup:
        client = LocalLLMClient([
            _server("primary", primary.url, timeout=0.1),
            _server("backup", backup.url, model="model-b"),
        ])
        started = time.monotonic()
        text, server = client.chat_with_server(_messages(), max_tokens=77)
        elapsed = time.monotonic() - started
    assert text == "backup-ok"
    assert server == "backup"
    assert elapsed < 1.0
    assert client.last_server == "backup"
    assert client.last_error == "primary: timeout"
    assert backup.hits[0]["body"]["model"] == "model-b"
    assert backup.hits[0]["body"]["max_tokens"] == 77


@pytest.mark.parametrize("status", [400, 401, 500])
def test_no_failover_on_400_401_500(status):
    with stub_llm([{"status": status, "body": {"error": "nope"},
                    }]) as primary, stub_llm([_ok("should-not-run")]) as backup:
        client = LocalLLMClient([
            _server("primary", primary.url),
            _server("backup", backup.url),
        ])
        with pytest.raises(LocalLLMError) as exc:
            client.chat(_messages())
    assert exc.value.server == "primary"
    # Readable reason: the JSON error code follows the status.
    assert exc.value.last_error == f"HTTP {status} nope"
    assert f"primary: HTTP {status} nope" in str(exc.value)
    assert len(primary.hits) == 1
    assert len(backup.hits) == 0
    assert client.last_server == ""
    assert client.last_error == f"primary: HTTP {status} nope"
    assert (client.status()["servers"][0]["last_error"]
            == f"HTTP {status} nope")


def test_all_servers_fail_raises_error_without_external_fallback(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("external provider must not be constructed")

    monkeypatch.setattr("hub.integrations.OpenAICompatClient", forbidden)
    monkeypatch.setattr("hub.integrations.OllamaCloudClient", forbidden)
    with stub_llm([{"status": 502}]) as primary, stub_llm([
            {"status": 503}]) as backup:
        config = HubConfig(
            llm_provider="qwen_local",
            llm_api_url="https://external.example/v1",
            llm_model="external-model",
            llm_api_key="external-secret",
            llm_servers=[
                {"name": "primary", "url": primary.url, "model": "model-a"},
                {"name": "backup", "url": backup.url, "model": "model-b"},
            ],
        )
        client = build_llm_client(config)
        assert isinstance(client, LocalLLMClient)
        with pytest.raises(LocalLLMError) as exc:
            client.chat(_messages())
    message = str(exc.value)
    assert "primary: HTTP 502" in message
    assert "backup: HTTP 503" in message
    assert "external" not in message
    assert exc.value.server == "backup"
    assert exc.value.last_error == "HTTP 503"
    assert len(exc.value.attempts) == 2
    assert client.last_server == ""
    assert client.last_error == "backup: HTTP 503"
    assert len(primary.hits) == 1 and len(backup.hits) == 1


def test_semaphore_limits_three_in_flight_per_server():
    with stub_llm([
        {"action": "sleep", "seconds": 0.25, "content": "ok"},
    ]) as primary:
        client = LocalLLMClient([_server("primary", primary.url)])
        results = []
        errors = []
        barrier = threading.Barrier(9)

        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(client.chat(_messages()))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(9)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
    assert not errors
    assert results == ["ok"] * 9
    assert primary.max_active == 3
    assert len(primary.hits) == 9


def test_payload_has_thinking_disabled_low_temperature_and_stream_false():
    with stub_llm([_ok("respuesta")]) as primary:
        client = LocalLLMClient([_server("primary", primary.url)])
        text = client.chat(_messages(), max_tokens=123)
    assert text == "respuesta"
    hit = primary.hits[0]
    assert hit["path"] == "/v1/chat/completions"
    body = hit["body"]
    assert body["model"] == "model-a"
    assert body["messages"] == _messages()
    assert body["max_tokens"] == 123
    assert body["stream"] is False
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert 0 <= body["temperature"] < 0.5


def test_default_timeout_is_120_and_server_timeout_overrides():
    seen = []

    def transport(url, headers, body, timeout):
        seen.append(timeout)
        return 200, json.dumps({
            "choices": [{"message": {"content": "ok"}}],
        }).encode("utf-8")

    client = LocalLLMClient(
        [_server("primary", "http://127.0.0.1:1/v1")], transport=transport)
    client.chat(_messages())
    assert seen == [120.0]

    client = LocalLLMClient(
        [_server("primary", "http://127.0.0.1:1/v1", timeout=7)],
        transport=transport)
    client.chat(_messages())
    assert seen[-1] == 7.0


def test_non_local_server_is_rejected_with_clear_error():
    with pytest.raises(ValueError, match="no es local") as exc:
        LocalLLMClient([_server(
            "cloud", "https://api.example.com/v1", model="model-a")])
    assert "cloud" in str(exc.value)
    assert "https://api.example.com/v1" in str(exc.value)

    with pytest.raises(ValueError, match="no es local"):
        create_llm_client("qwen_local", servers=[{
            "name": "cloud", "url": "https://api.example.com/v1",
            "model": "model-a",
        }])

    config = HubConfig(
        llm_provider="qwen_local",
        llm_servers=[{"name": "cloud",
                      "url": "https://api.example.com/v1",
                      "model": "model-a"}],
    )
    with pytest.raises(ValueError, match="no es local"):
        build_llm_client(config)

    for url in ("https://llm-a.example.ts.net/v1",
                "http://127.0.0.1:1/v1"):
        client = LocalLLMClient([_server("local", url)])
        assert client.servers[0].name == "local"


def test_key_never_in_logs_repr_or_errors(monkeypatch, caplog):
    secret = "super-secret-key-123"
    monkeypatch.setenv("TEST_LLM_KEY", secret)
    caplog.set_level(logging.DEBUG, logger="hub")
    with stub_llm([
        {"status": 401, "body": {"error": f"bad key {secret}"}},
    ]) as primary:
        client = LocalLLMClient([_server(
            "primary", primary.url, key_env="TEST_LLM_KEY")])
        with pytest.raises(LocalLLMError) as exc:
            client.chat(_messages())
        status = repr(client.status())
        server_repr = repr(client.servers[0])
        auth = primary.hits[0]["headers"].get("authorization")
    assert auth == f"Bearer {secret}"
    assert secret not in str(exc.value)
    assert secret not in repr(exc.value)
    assert secret not in repr(client)
    assert secret not in server_repr
    assert secret not in status
    assert secret not in caplog.text


def test_missing_content_is_error_not_failover():
    with stub_llm([{"status": 200, "body": {"choices": []}}]) as primary, \
            stub_llm([_ok("should-not-run")]) as backup:
        client = LocalLLMClient([
            _server("primary", primary.url),
            _server("backup", backup.url),
        ])
        with pytest.raises(LocalLLMError) as exc:
            client.chat(_messages())
    assert exc.value.server == "primary"
    assert exc.value.last_error == "JSON inválido"
    assert len(backup.hits) == 0
