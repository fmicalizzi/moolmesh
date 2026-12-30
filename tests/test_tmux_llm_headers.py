"""[[tmux.llm_servers]]: fixed headers, per-conversation session header,
``thinking_kwargs`` and readable HTTP errors (local fake HTTP server only)."""
import json
import logging
import os
import re
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import hub.config as config_module
from hub.config import HubConfig, load_config, save_config
from hub.llm_servers import (LLMServer, clean_headers, http_error_reason,
                             load_or_create_salt, parse_llm_servers,
                             request_headers, send_thinking_kwargs)
from hub.tmux import llm as llm_mod
from hub.tmux.llm import (LLMUnavailable, QwenClient, _default_transport,
                          phrase_for_pane, summary_for_window)

KEY = "sk-test-very-secret-key-123456"
SESSION_RE = re.compile(r"^ses_[0-9a-f]{32}$")
SUMMARY_REPLY = json.dumps({
    "resumen": "trabajo en curso", "completo": "detalle del trabajo",
    "vinetas": [{"pane": 0, "texto": "agente editando"}]})
PHRASE_REPLY = json.dumps({"frase": "agente editando", "motivo": "m",
                           "detalle": "d", "categoria": "agente"})


class _FakeServer:
    """OpenAI-compatible fake on 127.0.0.1; records every request."""

    def __init__(self):
        self.requests = []
        self.require_session = ""
        self.replies = []  # (status, body bytes, headers) per request
        self.default_reply = PHRASE_REPLY
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.requests.append({"path": self.path,
                                      "headers": dict(self.headers.items()),
                                      "body": body})
                if fake.replies:
                    status, payload, extra = fake.replies.pop(0)
                elif (fake.require_session
                      and not self.headers.get(fake.require_session)):
                    status, extra = 400, {}
                    payload = json.dumps({"error": {
                        "type": "invalid_request_error",
                        "message": f"missing header {fake.require_session}",
                    }}).encode()
                else:
                    status, extra = 200, {}
                    payload = json.dumps({"choices": [{"message": {
                        "content": fake.default_reply}}]}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                for name, value in extra.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def headers_of(self, index=-1):
        return {k.lower(): v for k, v in
                self.requests[index]["headers"].items()}


@pytest.fixture
def fake():
    server = _FakeServer()
    yield server
    server.close()


def _routed(fake_server):
    """Real HTTP transport that sends 'cloud' URLs to the local fake."""
    def transport(url, headers, body, timeout):
        path = url.split("/v1", 1)[1]
        return _default_transport(fake_server.url + path, headers, body,
                                  timeout)
    return transport


def _cloud(name="cloud", **kwargs):
    kwargs.setdefault("key_env", "TEST_CLOUD_KEY")
    return LLMServer(name=name, url="https://llm.example.com/v1", model="m",
                     **kwargs)


@pytest.fixture(autouse=True)
def _key_env(monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", KEY)
    monkeypatch.delenv("TEST_CLOUD_KEY_FILE", raising=False)


# --- fixed headers ----------------------------------------------------------

def test_fixed_headers_are_sent(fake, tmp_path):
    server = _cloud(headers={"X-Client": "moolmesh", "X-Team": "ops"})
    client = QwenClient([server], transport=_routed(fake),
                        salt_path=tmp_path / "salt")
    client.complete("s", "u")
    sent = fake.headers_of()
    assert sent["x-client"] == "moolmesh" and sent["x-team"] == "ops"
    assert sent["authorization"] == f"Bearer {KEY}"
    # No session header configured: no salt file is created.
    assert not (tmp_path / "salt").exists()


@pytest.mark.parametrize("name", [
    "Authorization", "authorization", "X-Api-Key", "api-key", "X-Auth-Token",
    "Cookie", "X-Client-Secret", "Proxy-Authorization", "x-access-token"])
def test_auth_looking_headers_are_dropped_with_warning(name):
    warnings = []
    servers = parse_llm_servers([{
        "name": "c", "url": "https://llm.example.com/v1", "model": "m",
        "headers": {name: "value", "X-Ok": "1"}}], warnings.append)
    assert servers[0]["headers"] == {"X-Ok": "1"}
    assert any("headers" in w and "secreto" in w for w in warnings)
    # Also at request time, for a server built directly.
    built = request_headers(LLMServer(name="c", url="https://x/v1", model="m",
                                      headers={name: "value"}), key="")
    assert name not in built and name.lower() not in {
        k.lower() for k in built}


@pytest.mark.parametrize("headers", [
    {"X-Ok": "a\r\nInjected: 1"}, {"X-Ok": "a\nb"}, {"X-Ok": 5},
    {"Bad Name": "v"}, {"Content-Type": "text/plain"}, {"Host": "evil"}])
def test_invalid_headers_are_dropped(headers):
    warnings = []
    assert clean_headers(headers, warnings.append) == {}
    assert warnings


def test_invalid_session_and_thinking_fields_fall_back():
    warnings = []
    servers = parse_llm_servers([{
        "name": "c", "url": "https://x/v1", "model": "m",
        "headers": "nope", "session_header": "Authorization",
        "session_prefix": "bad prefix!", "thinking_kwargs": "yes"}],
        warnings.append)
    assert len(servers) == 1
    server = servers[0]
    for key in ("headers", "session_header", "session_prefix",
                "thinking_kwargs"):
        assert key not in server
    assert len(warnings) >= 3


# --- session header ---------------------------------------------------------

def _session_server(**kwargs):
    return _cloud(session_header="x-opencode-session", session_prefix="ses_",
                  **kwargs)


def test_session_header_stable_per_window_and_pane(fake, tmp_path):
    salt = tmp_path / "state" / "salt"
    client = QwenClient([_session_server()], transport=_routed(fake),
                        salt_path=salt)
    fake.default_reply = SUMMARY_REPLY
    w1 = "window:devbox/work-session/@3"
    w2 = "window:devbox/work-session/@4"
    for conversation in (w1, w1, w2):
        summary_for_window(client, "mywindow", ["agente editando"],
                           conversation=conversation)
    fake.default_reply = PHRASE_REPLY
    p1 = "pane:devbox/%35"
    p2 = "pane:devbox/%36"
    for conversation in (p1, p1, p2):
        phrase_for_pane(client, "pantalla", "señales",
                        conversation=conversation)
    values = [fake.headers_of(i)["x-opencode-session"] for i in range(6)]
    for value in values:
        assert SESSION_RE.match(value)
        for name in ("devbox", "work", "session", "@3", "%35", "mywindow",
                     "window", "pane"):
            assert name not in value[len("ses_"):]
    assert values[0] == values[1] != values[2]
    assert values[3] == values[4] != values[5]
    assert len({values[0], values[2], values[3], values[5]}) == 4

    # Same salt file: a new client (a restart) emits the same values.
    again = QwenClient([_session_server()], transport=_routed(fake),
                       salt_path=salt)
    phrase_for_pane(again, "pantalla", "señales", conversation=p1)
    assert fake.headers_of()["x-opencode-session"] == values[3]

    # A different salt (another installation): different values.
    other = QwenClient([_session_server()], transport=_routed(fake),
                       salt_path=tmp_path / "other-salt")
    phrase_for_pane(other, "pantalla", "señales", conversation=p1)
    assert fake.headers_of()["x-opencode-session"] != values[3]


def test_salt_file_is_private_and_reused(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    first = load_or_create_salt()
    path = tmp_path / ".moolmesh" / "llm-session-salt"
    assert path.exists()
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_or_create_salt() == first
    assert len(first) == 32


def test_salt_never_logged(fake, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    salt_path = tmp_path / "salt"
    client = QwenClient([_session_server()], transport=_routed(fake),
                        salt_path=salt_path)
    client.complete("s", "u", conversation="pane:h/%1")
    salt_hex = salt_path.read_text().strip()
    assert salt_hex not in caplog.text
    assert salt_hex not in repr(client.servers[0])


def test_no_session_header_without_conversation(fake, tmp_path):
    client = QwenClient([_session_server()], transport=_routed(fake),
                        salt_path=tmp_path / "salt")
    client.complete("s", "u")
    assert "x-opencode-session" not in fake.headers_of()


def test_provider_requiring_session_header(fake, tmp_path):
    fake.require_session = "x-opencode-session"
    plain = QwenClient([_cloud()], transport=_routed(fake),
                       salt_path=tmp_path / "salt")
    with pytest.raises(LLMUnavailable):
        plain.complete("s", "u", conversation="pane:h/%1")
    error = plain.status()["servers"][0]["last_error"]
    assert error.startswith("HTTP 400")
    assert "missing header x-opencode-session" in error
    assert KEY not in error

    with_session = QwenClient([_session_server()], transport=_routed(fake),
                              salt_path=tmp_path / "salt")
    text, name = with_session.complete("s", "u", conversation="pane:h/%1")
    assert name == "cloud" and text


# --- chat_template_kwargs ---------------------------------------------------

@pytest.mark.parametrize("url,forced,expected", [
    ("https://llm.example.com/v1", None, False),
    ("http://127.0.0.1:9/v1", None, True),
    ("http://gpu.local/v1", None, True),
    ("https://llm.example.com/v1", True, True),
    ("http://127.0.0.1:9/v1", False, False),
])
def test_thinking_kwargs_default_and_override(fake, url, forced, expected):
    server = LLMServer(name="s", url=url, model="m", thinking_kwargs=forced)
    assert send_thinking_kwargs(server) is expected
    client = QwenClient([server], transport=_routed(fake))
    client.complete("s", "u")
    body = fake.requests[-1]["body"]
    if expected:
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    else:
        assert "chat_template_kwargs" not in body


def test_local_flag_keeps_thinking_kwargs(fake):
    server = LLMServer(name="s", url="https://llm.example.com/v1", model="m",
                       local=True)
    QwenClient([server], transport=_routed(fake)).complete("s", "u")
    assert fake.requests[-1]["body"]["chat_template_kwargs"] == {
        "enable_thinking": False}


def test_reasoning_only_reply_fails_over(fake):
    reasoning = json.dumps({"choices": [{"message": {
        "content": "", "reasoning_content": "thinking about it"}}]}).encode()
    fake.replies = [(200, reasoning, {})]
    client = QwenClient([_cloud("first"), _cloud("second")],
                        transport=_routed(fake))
    text, name = client.complete("s", "u")
    assert name == "second" and text == PHRASE_REPLY
    first = client.status()["servers"][0]
    assert first["ok"] is False and first["last_error"] == "respuesta inválida"


def test_reasoning_only_null_content_fails_over(fake):
    reasoning = json.dumps({"choices": [{"message": {
        "content": None, "reasoning_content": "x"}}]}).encode()
    fake.replies = [(200, reasoning, {})]
    client = QwenClient([_cloud("first"), _cloud("second")],
                        transport=_routed(fake))
    assert client.complete("s", "u")[1] == "second"


# --- readable errors --------------------------------------------------------

def test_429_and_403_readable_errors_without_key(fake):
    fake.replies = [
        (429, json.dumps({"error": {"message": "Rate limit reached",
                                    "type": "rate_limit_exceeded"}}).encode(),
         {"Retry-After": "30"}),
        (403, json.dumps({"error": {
            "code": "ip_not_allowed",
            "message": f"IP not allowed for key {KEY}"}}).encode(), {}),
    ]
    client = QwenClient([_cloud("a"), _cloud("b"), _cloud("c")],
                        transport=_routed(fake))
    text, name = client.complete("s", "u")
    assert name == "c"
    servers = client.status()["servers"]
    first, second = servers[0]["last_error"], servers[1]["last_error"]
    assert first.startswith("HTTP 429") and "rate limit" in first.lower()
    assert second.startswith("HTTP 403 ip_not_allowed (IP no permitida)")
    for error in (first, second):
        assert KEY not in error and "Bearer" not in error
        assert len(error) < 200

    # Retry-After: the next request skips "a" without contacting it.
    before = len(fake.requests)
    assert client.complete("s", "u")[1] == "b"
    assert len(fake.requests) == before + 1


def test_plain_text_error_body_is_not_echoed():
    assert http_error_reason(502, b"upstream says " + KEY.encode()) == (
        "HTTP 502")
    assert http_error_reason(429, b"") == "HTTP 429 rate limit"
    assert http_error_reason(403, b'{"error": "ip_not_allowed"}') == (
        "HTTP 403 ip_not_allowed (IP no permitida)")
    reason = http_error_reason(
        401, json.dumps({"error": {"message": f"Bearer {KEY} invalid"}}),
        key=KEY)
    assert KEY not in reason and reason.startswith("HTTP 401")


def test_two_tuple_transports_still_work():
    def transport(url, headers, body, timeout):
        return 429, b""
    client = QwenClient([_cloud()], transport=transport)
    with pytest.raises(LLMUnavailable) as exc:
        client.complete("s", "u")
    assert "HTTP 429 rate limit" in str(exc.value)


# --- config -----------------------------------------------------------------

def test_config_round_trip_new_fields(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    path.write_text('''[tmux]
[[tmux.llm_servers]]
name = "cloud"
url = "https://llm.example.com/v1"
model = "m"
key_env = "CLOUD_KEY"
headers = { "X-Client" = "moolmesh", "Authorization" = "Bearer nope" }
session_header = "x-opencode-session"
session_prefix = "ses_"
thinking_kwargs = true

[[tmux.llm_servers]]
name = "local"
url = "http://localhost:8000/v1"
model = "m"
''', encoding="utf-8")
    config = load_config()
    cloud, local = config.tmux_llm_servers
    assert cloud["headers"] == {"X-Client": "moolmesh"}
    assert cloud["session_header"] == "x-opencode-session"
    assert cloud["session_prefix"] == "ses_"
    assert cloud["thinking_kwargs"] is True
    for key in ("headers", "session_header", "session_prefix",
                "thinking_kwargs"):
        assert key not in local
    save_config(config)
    text = path.read_text(encoding="utf-8")
    assert "Bearer nope" not in text
    assert text.count("session_header") == 1
    assert load_config().tmux_llm_servers == config.tmux_llm_servers
    # The service builds LLMServer objects straight from these dicts.
    servers = [llm_mod.LLMServer(**entry) for entry in config.tmux_llm_servers]
    assert servers[0].session_prefix == "ses_"


def test_digest_servers_ignore_session_header(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    path.write_text('''[llm]
provider = "qwen_local"
[[llm.servers]]
name = "local"
url = "http://localhost:8000/v1"
model = "m"
headers = { "X-Client" = "moolmesh" }
session_header = "x-opencode-session"
thinking_kwargs = false
''', encoding="utf-8")
    server = load_config().llm_servers[0]
    assert server["headers"] == {"X-Client": "moolmesh"}
    assert server["thinking_kwargs"] is False
    assert "session_header" not in server


def test_digest_client_applies_headers_and_thinking(fake):
    from hub.integrations.local_llm_client import LocalLLMClient
    client = LocalLLMClient([{
        "name": "local", "url": fake.url, "model": "m",
        "headers": {"X-Client": "moolmesh"}, "thinking_kwargs": False}])
    client.chat([{"role": "user", "content": "hola"}])
    assert fake.headers_of()["x-client"] == "moolmesh"
    assert "chat_template_kwargs" not in fake.requests[-1]["body"]
    default = LocalLLMClient([{"name": "local", "url": fake.url,
                               "model": "m"}])
    default.chat([{"role": "user", "content": "hola"}])
    assert fake.requests[-1]["body"]["chat_template_kwargs"] == {
        "enable_thinking": False}


def test_hubconfig_default_has_no_servers():
    assert HubConfig().tmux_llm_servers == []
