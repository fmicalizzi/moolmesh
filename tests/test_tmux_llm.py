"""hub.tmux.llm: key reading, QwenClient failover, prompts and parsing."""
import json
import socket
import pytest

from hub.tmux.llm import (CATEGORY_LIMITS, KIND_HINTS, LLMServer,
                          LLMUnavailable, QwenClient, fallback_summary,
                          pane_kind, phrase_for_pane, read_key,
                          summary_for_window)
from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR)


def _server(name="s1", url="http://fake.local/v1", model="qwen",
            key_file="", key_var="KEY"):
    return LLMServer(name=name, url=url, model=model,
                     key_file=key_file, key_var=key_var)


def _ok_body(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def _key_file(tmp_path, name="keys.env", text="TEST_KEY=secret-value\n"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_read_key_variants(tmp_path, monkeypatch):
    path = _key_file(tmp_path, text=(
        "# comment\n"
        "export A=one\n"
        "B = 'two words'\n"
        'C="three"\n'
        "OTHER=no\n"
        "A=last\n"
    ))
    assert read_key(path, "A") == "last"
    assert read_key(path, "B") == "two words"
    assert read_key(path, "C") == "three"
    assert read_key(path, "MISSING") == ""
    assert read_key(str(tmp_path / "nope.env"), "A") == ""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "home.env").write_text("X=expanded\n", encoding="utf-8")
    assert read_key("~/home.env", "X") == "expanded"


def test_qwen_client_payload_and_success(tmp_path):
    key_path = _key_file(tmp_path)
    seen = {}

    def transport(url, headers, body, timeout):
        seen["url"] = url
        seen["headers"] = headers
        seen["body"] = json.loads(body.decode())
        seen["timeout"] = timeout
        return 200, _ok_body("hola")

    client = QwenClient([_server(key_file=key_path, key_var="TEST_KEY")],
                        transport=transport, timeout=7)
    text, name = client.complete("sys", "usr", max_tokens=55)
    assert (text, name) == ("hola", "s1")
    assert seen["url"] == "http://fake.local/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer secret-value"
    assert seen["timeout"] == 7
    body = seen["body"]
    assert body["model"] == "qwen"
    assert body["messages"] == [{"role": "system", "content": "sys"},
                                {"role": "user", "content": "usr"}]
    assert body["max_tokens"] == 55 and body["temperature"] == 0.2
    assert body["stream"] is False
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    st = client.status()
    assert st["servers"] == [{"name": "s1", "ok": True, "inflight": 0,
                              "last_error": ""}]
    assert st["requests_per_min"] == 1.0


def test_qwen_client_reads_key_on_every_call(tmp_path):
    key_path = _key_file(tmp_path)
    auth = []

    def transport(url, headers, body, timeout):
        auth.append(headers.get("Authorization"))
        return 200, _ok_body("ok")

    client = QwenClient([_server(key_file=key_path, key_var="TEST_KEY")],
                        transport=transport)
    client.complete("s", "u")
    _key_file(tmp_path, text="TEST_KEY=second\n")
    client.complete("s", "u")
    assert auth == ["Bearer secret-value", "Bearer second"]


def test_qwen_client_failover_and_status(tmp_path):
    key_path = _key_file(tmp_path)
    calls = []

    def transport(url, headers, body, timeout):
        calls.append(url.rsplit("/", 1)[0])
        if len(calls) == 1:
            return 503, b"down"
        if len(calls) == 2:
            raise TimeoutError("slow")
        if len(calls) == 3:
            return 200, b"not json"
        return 200, _ok_body("from-s3")

    servers = [_server("s1", "http://a/v1", key_file=key_path, key_var="TEST_KEY"),
               _server("s2", "http://b/v1", key_file=key_path, key_var="TEST_KEY"),
               _server("s3", "http://c/v1", key_file=key_path, key_var="TEST_KEY"),
               _server("s4", "http://d/v1", key_file=key_path, key_var="TEST_KEY")]
    client = QwenClient(servers, transport=transport)
    assert client.complete("s", "u") == ("from-s3", "s4")
    st = client.status()
    by_name = {s["name"]: s for s in st["servers"]}
    assert by_name["s1"]["ok"] is False and "503" in by_name["s1"]["last_error"]
    assert by_name["s2"]["ok"] is False and by_name["s2"]["last_error"] == "timeout"
    assert by_name["s3"]["ok"] is False and "JSON" in by_name["s3"]["last_error"]
    assert by_name["s4"]["ok"] is True and by_name["s4"]["last_error"] == ""
    assert st["requests_per_min"] == 4.0
    assert all(s["inflight"] == 0 for s in st["servers"])


def test_qwen_client_timeout_network_and_status_zero():
    errors = ["status0", "502", "net", "ok"]

    def transport(url, headers, body, timeout):
        kind = errors.pop(0)
        if kind == "status0":
            return 0, b""
        if kind == "502":
            return 502, b"bad gateway"
        if kind == "net":
            raise socket.timeout("timed out")
        return 200, _ok_body("fine")

    servers = [_server(f"s{i}", f"http://h{i}/v1") for i in range(4)]
    client = QwenClient(servers, transport=transport)
    assert client.complete("s", "u") == ("fine", "s3")
    st = client.status()
    assert [s["last_error"] for s in st["servers"][:3]] == [
        "HTTP 0", "HTTP 502", "timeout"]


def test_qwen_client_all_fail_never_leaks_key_or_body(tmp_path):
    key_path = _key_file(tmp_path, text="TEST_KEY=supersecretkey\n")

    def transport(url, headers, body, timeout):
        return 200, b'{"error": "nope supersecretkey"}'

    client = QwenClient([_server("s1", "http://a/v1", key_file=key_path,
                                 key_var="TEST_KEY")], transport=transport)
    with pytest.raises(LLMUnavailable) as exc:
        client.complete("s", "u")
    msg = str(exc.value)
    assert "s1:" in msg
    assert "supersecretkey" not in msg


def test_qwen_client_all_servers_down_message():
    def transport(url, headers, body, timeout):
        return 503, b"key should not leak"

    client = QwenClient([_server("one", "http://a/v1"),
                         _server("two", "http://b/v1")], transport=transport)
    with pytest.raises(LLMUnavailable) as exc:
        client.complete("s", "u")
    msg = str(exc.value)
    assert "one:" in msg and "two:" in msg
    assert "key should not leak" not in msg


class _FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user, max_tokens=200):
        self.calls.append((system, user, max_tokens))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, tuple) else (reply, "srv")


def test_phrase_for_pane_parses_json_and_fenced_json():
    raw = '```json\n{"frase": "Claude corre tests", "semaforo": "verde", "motivo": "activo"}\n```'
    fake = _FakeLLM([(raw, "srv-a")])
    ph = phrase_for_pane(fake, "pantalla", "ACTIVO")
    assert ph.text == "Claude corre tests"
    assert ph.light == "verde" and ph.reason == "activo"
    assert ph.server == "srv-a" and ph.generated_at > 0
    system, user, _ = fake.calls[0]
    assert "JSON" in system and "semaforo" in system
    assert "pantalla" in user and "ACTIVO" in user


def test_phrase_for_pane_retries_once_then_succeeds():
    bad = '{"frase": "", "semaforo": "verde"}'
    good = 'texto antes {"frase": "espera permiso", "semaforo": "rojo", "motivo": "y/n"} fin'
    fake = _FakeLLM([bad, good])
    ph = phrase_for_pane(fake, "ctx", "ESPERA")
    assert ph.text == "espera permiso" and ph.light == "rojo"
    assert len(fake.calls) == 2


def test_phrase_for_pane_invalid_twice_returns_error():
    fake = _FakeLLM([('{"semaforo": "purple", "frase": "x"}', "s"),
                     ('{"semaforo": "verde"}', "s")])
    ph = phrase_for_pane(fake, "ctx", "ACTIVO")
    assert ph.text == "" and ph.light is None
    assert ph.error == "respuesta inválida del LLM"
    assert len(fake.calls) == 2


def test_phrase_for_pane_truncates_phrase_to_category_limit():
    limits = {
        CAT_AGENT: 120, CAT_SYSTEM_MONITOR: 80, CAT_FLOW_MONITOR: 60,
        CAT_SERVER: 80, CAT_SHELL_RUNNING: 100, CAT_EDITOR: 60, CAT_SSH: 60,
        CAT_OTHER: 60, CAT_SHELL_IDLE: 60,
    }
    assert CATEGORY_LIMITS == limits
    for category, limit in limits.items():
        fake = _FakeLLM([json.dumps({"frase": "a" * 200,
                                     "semaforo": "ambar"})])
        ph = phrase_for_pane(fake, "ctx", "QUIETO", category=category)
        assert len(ph.text) == limit and ph.light == "ambar"


def test_pane_kind_is_a_category_alias():
    assert pane_kind("htop", "") == CAT_SYSTEM_MONITOR
    assert pane_kind("claude", "") == CAT_AGENT
    assert pane_kind("bash", "") == CAT_SHELL_IDLE
    assert pane_kind("vim", "") == CAT_EDITOR
    assert pane_kind("tail", "") == CAT_SERVER
    assert pane_kind("pytest", "") == CAT_SHELL_RUNNING
    assert pane_kind("", "") == CAT_OTHER


def test_phrase_for_pane_user_includes_category_and_format_hint():
    for category in (CAT_AGENT, CAT_SYSTEM_MONITOR, CAT_FLOW_MONITOR,
                     CAT_SERVER, CAT_SHELL_RUNNING, CAT_EDITOR, CAT_SSH,
                     CAT_OTHER):
        fake = _FakeLLM([json.dumps({"frase": "CPU 87 %",
                                     "semaforo": "verde",
                                     "detalle": "load 2.1"})])
        ph = phrase_for_pane(fake, "pantalla", "estado=ACTIVO",
                             category=category)
        assert ph.detail == "load 2.1"
        _system, user, _ = fake.calls[0]
        assert f"Categoría: {category}. Formato: {KIND_HINTS[category]}" in user
        assert "estado=ACTIVO" in user and "pantalla" in user


def test_phrase_for_pane_category_positional_and_old_kind_keyword():
    fake = _FakeLLM([json.dumps({"frase": "x", "semaforo": "verde"})])
    phrase_for_pane(fake, "ctx", "x", CAT_FLOW_MONITOR)
    assert f"Categoría: {CAT_FLOW_MONITOR}." in fake.calls[0][1]
    fake = _FakeLLM([json.dumps({"frase": "x", "semaforo": "verde"})])
    phrase_for_pane(fake, "ctx", "x", kind=CAT_SERVER)
    assert f"Categoría: {CAT_SERVER}." in fake.calls[0][1]


def test_phrase_for_pane_parses_optional_llm_category():
    fake = _FakeLLM([json.dumps({"frase": "x", "semaforo": "verde",
                                 "categoria": "servidor"})])
    ph = phrase_for_pane(fake, "ctx", "x", category="shell_ejecutando")
    assert ph.llm_category == "servidor"

    fake = _FakeLLM([json.dumps({"frase": "x", "semaforo": "verde",
                                 "categoria": "inventada"})])
    ph = phrase_for_pane(fake, "ctx", "x", category="otro")
    assert ph.llm_category == ""

    fake = _FakeLLM([json.dumps({"frase": "x", "semaforo": "verde"})])
    assert phrase_for_pane(fake, "ctx", "x", category="otro").llm_category == ""


def test_system_pane_prompt_requests_optional_category():
    from hub.tmux.llm import SYSTEM_PANE
    assert "categoria" in SYSTEM_PANE and "opcional" in SYSTEM_PANE
    for category in (CAT_AGENT, CAT_SYSTEM_MONITOR, CAT_FLOW_MONITOR,
                     CAT_SERVER, CAT_SHELL_RUNNING, CAT_SHELL_IDLE,
                     CAT_EDITOR, CAT_SSH, CAT_OTHER):
        assert category in SYSTEM_PANE


def test_phrase_for_pane_detail_is_optional_and_truncated_to_300():
    fake = _FakeLLM([json.dumps({"frase": "ok", "semaforo": "verde"})])
    assert phrase_for_pane(fake, "ctx", "x").detail == ""

    long_detail = "d" * 400
    fake = _FakeLLM([json.dumps({"frase": "ok", "semaforo": "verde",
                                 "detalle": long_detail})])
    ph = phrase_for_pane(fake, "ctx", "x")
    assert len(ph.detail) == 300 and ph.detail == "d" * 300


def test_phrase_for_pane_redacts_secret_from_phrase_detail_and_reason():
    token = "ghp_" + "a" * 24
    raw = json.dumps({
        "frase": f"token {token}",
        "detalle": f"usa {token} en el comando",
        "semaforo": "ambar",
        "motivo": f"vio {token}",
    })
    fake = _FakeLLM([raw])
    ph = phrase_for_pane(fake, "ctx", "QUIETO")
    assert token not in ph.text and "[REDACTADO]" in ph.text
    assert token not in ph.detail and "[REDACTADO]" in ph.detail
    assert token not in ph.reason and "[REDACTADO]" in ph.reason


def test_summary_for_window_and_fallback():
    fake = _FakeLLM([("- resumen de la ventana\nsegunda línea", "srv")])
    ph = summary_for_window(fake, "work", ["pane uno", "pane dos"])
    assert ph.text == "resumen de la ventana"
    assert ph.server == "srv" and ph.light is None
    assert "work" in fake.calls[0][1] and "pane uno" in fake.calls[0][1]
    assert fallback_summary([("rojo", "ESPERA"), ("verde", "ACTIVO")]) == (
        "2 panes: 1 pide permiso, 1 trabajando")
    assert fallback_summary([]) == "sin panes"


def test_at_most_two_in_flight_per_server_even_with_failover():
    """Failover never pushes a server past max_per_server concurrent requests."""
    import threading
    import time as _time
    from hub.tmux.llm import LLMServer, QwenClient

    lock = threading.Lock()
    inflight: dict[str, int] = {}
    peak: dict[str, int] = {}

    def transport(url, headers, body, timeout):
        name = "a" if "//a." in url else "b"
        with lock:
            inflight[name] = inflight.get(name, 0) + 1
            peak[name] = max(peak.get(name, 0), inflight[name])
        _time.sleep(0.05)
        with lock:
            inflight[name] -= 1
        if name == "a":
            return 503, b""
        return 200, b'{"choices":[{"message":{"content":"ok"}}]}'

    client = QwenClient([LLMServer("a", "https://a.example/v1", "m", "", ""),
                         LLMServer("b", "https://b.example/v1", "m", "", "")],
                        transport=transport, max_per_server=2)
    threads = [threading.Thread(target=client.complete, args=("s", "u")) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak["a"] <= 2 and peak["b"] <= 2


def test_light_word_with_accent_or_synonym_is_accepted():
    from hub.tmux.llm import _validated_phrase
    for word, light in (("ámbar", "ambar"), ("Ámbar ", "ambar"), ("amarillo", "ambar"),
                        ("Verde", "verde"), ("grey", "gris")):
        got = _validated_phrase('{"frase": "CPU 40 %", "semaforo": "' + word + '"}')
        assert got is not None and got[1] == light
    assert _validated_phrase('{"frase": "x", "semaforo": "azul"}') is None
