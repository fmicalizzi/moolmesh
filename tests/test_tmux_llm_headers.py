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


# --- W2 fixes: salt robustness (H-1) ----------------------------------------

import hub.llm_servers as servers_mod  # noqa: E402
from hub.config import _toml_escape  # noqa: E402
from hub.llm_servers import SALT_MIN_BYTES, header_looks_secret  # noqa: E402

SALT_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


@pytest.fixture
def _fast_salt_retries(monkeypatch):
    monkeypatch.setattr(servers_mod, "_SALT_RETRY_DELAY", 0.001)
    servers_mod._salt_warned.clear()
    yield
    servers_mod._salt_warned.clear()


@pytest.mark.parametrize("content", [
    "", "\n", "abcd", "ab" * 31, "AB" * 32, "zz" * 32, "ab" * 33])
def test_invalid_salt_file_is_regenerated(tmp_path, content,
                                          _fast_salt_retries):
    """Empty / truncated / malformed salt → a fresh valid salt, never b''."""
    path = tmp_path / "salt"
    path.write_text(content, encoding="ascii")
    salt = load_or_create_salt(path)
    assert len(salt) == 32
    on_disk = path.read_text(encoding="ascii").strip()
    assert SALT_HEX_RE.match(on_disk) and bytes.fromhex(on_disk) == salt
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_or_create_salt(path) == salt
    # No temporary files are left behind.
    assert [p.name for p in tmp_path.iterdir()] == ["salt"]


def test_empty_salt_file_still_sends_session_header(fake, tmp_path,
                                                    _fast_salt_retries):
    fake.require_session = "x-opencode-session"
    path = tmp_path / "salt"
    path.write_text("", encoding="ascii")
    client = QwenClient([_session_server()], transport=_routed(fake),
                        salt_path=path)
    text, name = client.complete("s", "u", conversation="pane:h/%1")
    assert name == "cloud" and text
    assert SESSION_RE.match(fake.headers_of()["x-opencode-session"])


def test_concurrent_salt_creation_is_atomic(tmp_path, _fast_salt_retries):
    path = tmp_path / "state" / "salt"
    workers = 12
    barrier = threading.Barrier(workers)
    results: list[bytes] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def run():
        try:
            barrier.wait()
            salt = load_or_create_salt(path)
            with lock:
                results.append(salt)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    for _ in range(5):  # a few rounds: each from an absent file
        if path.exists():
            path.unlink()
        results.clear()
        threads = [threading.Thread(target=run) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors
        assert len(results) == workers
        assert len(set(results)) == 1
        assert len(results[0]) == 32
        assert bytes.fromhex(path.read_text().strip()) == results[0]
        assert [p.name for p in path.parent.iterdir()] == ["salt"]


def test_unwritable_salt_dir_uses_memory_salt_with_one_warning(
        tmp_path, caplog, _fast_salt_retries, monkeypatch):
    def deny(*args, **kwargs):
        raise PermissionError("read-only")
    monkeypatch.setattr(servers_mod, "_publish_salt", deny)
    caplog.set_level(logging.WARNING, logger="hub.LLMServers")
    path = tmp_path / "ro" / "salt"
    first = load_or_create_salt(path)
    second = load_or_create_salt(path)
    assert len(first) == 32 and len(second) == 32
    warnings = [r for r in caplog.records if "sal en memoria" in r.getMessage()]
    assert len(warnings) == 1
    assert str(path.parent) in warnings[0].getMessage()
    for salt in (first, second):
        assert salt.hex() not in caplog.text


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_existing_salt_gets_mode_0600(tmp_path):
    path = tmp_path / "salt"
    path.write_text("ab" * 32 + "\n", encoding="ascii")
    os.chmod(path, 0o644)
    assert load_or_create_salt(path) == bytes.fromhex("ab" * 32)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("salt", [b"", b"short", b"x" * (SALT_MIN_BYTES - 1)])
def test_short_salt_is_an_error(salt):
    server = _session_server()
    with pytest.raises(ValueError):
        request_headers(server, conversation="pane:h/%1", salt=salt)
    with pytest.raises(ValueError):
        request_headers(server, conversation="pane:h/%1", salt=None)
    # Without a conversation there is no session header and no error.
    assert "x-opencode-session" not in request_headers(server, salt=salt)


def test_qwen_client_short_salt_fails_the_server(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "load_or_create_salt", lambda path: b"")
    client = QwenClient([_session_server(), _cloud("plain")],
                        transport=_routed(fake), salt_path=tmp_path / "s")
    text, name = client.complete("s", "u", conversation="pane:h/%1")
    assert name == "plain" and text
    assert client.status()["servers"][0]["last_error"] == (
        "sal de sesión inválida")
    assert len(fake.requests) == 1


# --- W2 fixes: header values and TOML (H-2) ---------------------------------

@pytest.mark.parametrize("value", ["a\u0007b", "café €", "x\x7f", "a\x00"])
def test_header_values_outside_visible_ascii_are_dropped(value):
    warnings = []
    assert clean_headers({"X-Ok": value, "X-Fine": "a b\tc~"},
                         warnings.append) == {"X-Fine": "a b\tc~"}
    assert len(warnings) == 1 and "X-Ok" in warnings[0]
    assert value not in warnings[0]


def test_toml_escape_control_chars_round_trip():
    import tomllib
    for value in ("m\u0007", "a\x00b\x1fc\x7fd", 'q"\\\n\r\t€'):
        doc = f'v = "{_toml_escape(value)}"\n'
        assert tomllib.loads(doc)["v"] == value
    assert _toml_escape("m\u0007") == "m\\u0007"


def test_control_char_model_and_header_survive_reload(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    path.write_text('''[tmux]
[[tmux.llm_servers]]
name = "cloud"
url = "https://llm.example.com/v1"
model = "m\\u0007"
headers = { "X-Ctl" = "a\\u0007b", "X-Euro" = "café €", "X-Ok" = "1" }
''', encoding="utf-8")
    config = load_config()
    server = config.tmux_llm_servers[0]
    assert server["model"] == "m\u0007"
    assert server["headers"] == {"X-Ok": "1"}
    save_config(config)
    again = load_config()  # used to raise TOMLDecodeError (raw BEL)
    assert again.tmux_llm_servers == config.tmux_llm_servers


# --- W2 fixes: more secret-looking header names (H-3) -----------------------

@pytest.mark.parametrize("name", [
    "X-Pass", "X-Jwt", "Bearer", "X-Bearer-Id", "Signature", "X-Signature",
    "Sig", "X-Sig", "X-Csrf", "X-Csrf-Header", "X-Xsrf", "X-Xsrf-Token",
    "X-Session-Id", "Session", "X-Private", "Private-Id"])
def test_more_secret_looking_headers_are_dropped(name):
    assert header_looks_secret(name)
    warnings = []
    servers = parse_llm_servers([{
        "name": "c", "url": "https://llm.example.com/v1", "model": "m",
        "headers": {name: "value", "X-Ok": "1"}}], warnings.append)
    assert servers[0]["headers"] == {"X-Ok": "1"}
    assert any("secreto" in w for w in warnings)
    built = request_headers(LLMServer(name="c", url="https://x/v1", model="m",
                                      headers={name: "value"}))
    assert name.lower() not in {k.lower() for k in built}


@pytest.mark.parametrize("name", [
    "X-Design", "X-Signal", "X-Assigned-To", "X-Passthrough",
    "X-Bypass-Cache", "X-Private-Network-Access"])
def test_innocent_names_with_short_parts_are_kept(name):
    # sig/pass/jwt/private only count as a whole -/_/. segment.
    assert not header_looks_secret(name)
    warnings = []
    servers = parse_llm_servers([{
        "name": "c", "url": "https://llm.example.com/v1", "model": "m",
        "headers": {name: "value"}}], warnings.append)
    assert servers[0]["headers"] == {name: "value"}
    assert not warnings


@pytest.mark.parametrize("name", ["X-Password", "X-Passwd", "X_Pass",
                                  "x.jwt", "X-Private-Key", "X-Sig-256",
                                  "X-Private-Id", "X-Network-Private"])
def test_password_and_segment_variants_still_dropped(name):
    assert header_looks_secret(name)


def test_passcode_and_passphrase_dropped_passthrough_kept():
    for name in ("X-Passcode", "X-Passphrase"):
        assert header_looks_secret(name)
        warnings = []
        servers = parse_llm_servers([{
            "name": "c", "url": "https://llm.example.com/v1", "model": "m",
            "headers": {name: "value", "X-Ok": "1"}}], warnings.append)
        assert servers[0]["headers"] == {"X-Ok": "1"}
        assert any("secreto" in w for w in warnings)
    for name in ("X-Passthrough", "X-Bypass-Cache"):
        assert not header_looks_secret(name)


def test_configured_session_header_still_allowed(fake, tmp_path):
    warnings = []
    servers = parse_llm_servers([{
        "name": "c", "url": "https://llm.example.com/v1", "model": "m",
        "session_header": "x-opencode-session",
        "headers": {"x-opencode-session": "fixed", "X-Ok": "1"}}],
        warnings.append)
    # The configured session_header is accepted; a fixed *session* header
    # (even with the same name) is rejected.
    assert servers[0]["session_header"] == "x-opencode-session"
    assert servers[0]["headers"] == {"X-Ok": "1"}
    assert len(warnings) == 1 and "x-opencode-session" in warnings[0]
    client = QwenClient([_session_server()], transport=_routed(fake),
                        salt_path=tmp_path / "salt")
    client.complete("s", "u", conversation="pane:h/%1")
    assert SESSION_RE.match(fake.headers_of()["x-opencode-session"])
    # The session exception does not extend to other secret-looking parts.
    assert parse_llm_servers([{
        "name": "c", "url": "https://x/v1", "model": "m",
        "session_header": "x-session-token"}], warnings.append)[0].get(
        "session_header") is None


# --- W2 fixes: short key redaction (H-4) and 429 wording (OBS-5) ------------

SHORT_KEY = "k.short+1234"


def test_short_key_is_redacted_from_last_error(fake, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", SHORT_KEY)
    assert http_error_reason(
        401, json.dumps({"error": {"code": "invalid_api_key",
                                   "message": f"bad key {SHORT_KEY}"}}),
        key=SHORT_KEY).startswith("HTTP 401 invalid_api_key")
    fake.replies = [
        (401, json.dumps({"error": {
            "code": "invalid_api_key",
            "message": f"key {SHORT_KEY} rejected ({SHORT_KEY})"}}).encode(),
         {}),
        (403, f"forbidden for {SHORT_KEY}".encode(), {}),
    ]
    client = QwenClient([_cloud("a"), _cloud("b"), _cloud("c")],
                        transport=_routed(fake))
    assert client.complete("s", "u")[1] == "c"
    first, second = (s["last_error"] for s in client.status()["servers"][:2])
    assert first.startswith("HTTP 401 invalid_api_key (clave inválida)")
    assert "***" in first
    assert second == "HTTP 403 prohibido"
    for error in (first, second):
        assert SHORT_KEY not in error and "short+1234" not in error


def test_429_has_no_redundant_rate_limit_label():
    with_hint = http_error_reason(429, json.dumps({"error": {
        "code": "rate_limit_exceeded", "message": "slow down"}}))
    assert with_hint == ("HTTP 429 rate_limit_exceeded "
                         "(límite de peticiones): slow down")
    other = http_error_reason(429, json.dumps({"error": {
        "code": "too_many_requests"}}))
    assert other == "HTTP 429 too_many_requests (rate limit)"
    assert http_error_reason(429, b"") == "HTTP 429 rate limit"


# --- W2 fixes: digests (OBS-3, OBS-4) ----------------------------------------

def test_digest_session_header_warning_text(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="hub.Config")
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    path.write_text('''[llm]
provider = "qwen_local"
[[llm.servers]]
name = "local"
url = "http://localhost:8000/v1"
model = "m"
session_header = "x-opencode-session"
''', encoding="utf-8")
    load_config()
    messages = [r.getMessage() for r in caplog.records
                if "session_header" in r.getMessage()]
    assert messages == ["[llm] servers.session_header solo se usa en "
                        "[[tmux.llm_servers]]; se ignora"]


def test_digest_client_readable_http_errors(fake):
    from hub.integrations.local_llm_client import LocalLLMClient, LocalLLMError
    fake.replies = [(403, json.dumps({"error": {
        "code": "ip_not_allowed", "message": f"no {KEY}"}}).encode(), {})]
    client = LocalLLMClient([{"name": "local", "url": fake.url, "model": "m",
                              "key_env": "TEST_CLOUD_KEY"}])
    with pytest.raises(LocalLLMError) as exc:
        client.chat([{"role": "user", "content": "hola"}])
    assert exc.value.last_error.startswith(
        "HTTP 403 ip_not_allowed (IP no permitida)")
    assert KEY not in exc.value.last_error
