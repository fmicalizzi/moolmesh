"""hub.tmux.llm: key reading, QwenClient failover, prompts and parsing."""
import json
import socket
import pytest

from hub.tmux.llm import (CATEGORY_LIMITS, KIND_HINTS, LLMServer,
                          LLMUnavailable, QwenClient, fallback_summary,
                          pane_kind, phrase_for_pane, read_key,
                          resolve_key, server_is_local, summary_for_window)
from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR)


def _server(name="s1", url="http://fake.local/v1", model="qwen",
            key_file="", key_var="KEY", **kwargs):
    return LLMServer(name=name, url=url, model=model,
                     key_file=key_file, key_var=key_var, **kwargs)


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
                              "last_error": "", "cloud": False}]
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
    raw = '```json\n{"frase": "Claude corre tests", "detalle": "3 tests"}\n```'
    fake = _FakeLLM([(raw, "srv-a")])
    ph = phrase_for_pane(fake, "pantalla", "ACTIVO")
    assert ph.text == "Claude corre tests" and ph.detail == "3 tests"
    assert ph.light is None
    assert ph.server == "srv-a" and ph.generated_at > 0
    system, user, _ = fake.calls[0]
    assert "JSON" in system and "semaforo" not in system
    assert "motivo" not in system
    assert "pantalla" in user and "ACTIVO" in user


def test_phrase_for_pane_retries_once_then_succeeds():
    bad = '{"frase": ""}'
    good = 'texto antes {"frase": "espera permiso", "detalle": "pide (y/n)"} fin'
    fake = _FakeLLM([bad, good])
    ph = phrase_for_pane(fake, "ctx", "ESPERA")
    assert ph.text == "espera permiso" and ph.detail == "pide (y/n)"
    assert ph.light is None
    assert len(fake.calls) == 2


def test_phrase_for_pane_invalid_twice_returns_error():
    fake = _FakeLLM([('{"detalle": "sin frase"}', "s"),
                     ('{"frase": 5}', "s")])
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
        fake = _FakeLLM([json.dumps({"frase": "a" * 200})])
        ph = phrase_for_pane(fake, "ctx", "QUIETO", category=category)
        assert len(ph.text) == limit and ph.light is None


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
                                     "detalle": "load 2.1"})])
        ph = phrase_for_pane(fake, "pantalla", "estado=ACTIVO",
                             category=category)
        assert ph.detail == "load 2.1"
        _system, user, _ = fake.calls[0]
        assert f"Categoría: {category}. Formato: {KIND_HINTS[category]}" in user
        assert "estado=ACTIVO" in user and "pantalla" in user


def test_phrase_for_pane_category_positional_and_old_kind_keyword():
    fake = _FakeLLM([json.dumps({"frase": "x"})])
    phrase_for_pane(fake, "ctx", "x", CAT_FLOW_MONITOR)
    assert f"Categoría: {CAT_FLOW_MONITOR}." in fake.calls[0][1]
    fake = _FakeLLM([json.dumps({"frase": "x"})])
    phrase_for_pane(fake, "ctx", "x", kind=CAT_SERVER)
    assert f"Categoría: {CAT_SERVER}." in fake.calls[0][1]


def test_phrase_for_pane_parses_optional_llm_category():
    fake = _FakeLLM([json.dumps({"frase": "x",
                                 "categoria": "servidor"})])
    ph = phrase_for_pane(fake, "ctx", "x", category="shell_ejecutando")
    assert ph.llm_category == "servidor"

    fake = _FakeLLM([json.dumps({"frase": "x",
                                 "categoria": "inventada"})])
    ph = phrase_for_pane(fake, "ctx", "x", category="otro")
    assert ph.llm_category == ""

    fake = _FakeLLM([json.dumps({"frase": "x"})])
    assert phrase_for_pane(fake, "ctx", "x", category="otro").llm_category == ""


def test_system_pane_prompt_requests_optional_category():
    from hub.tmux.llm import SYSTEM_PANE
    assert "categoria" in SYSTEM_PANE and "opcional" in SYSTEM_PANE
    assert "semaforo" not in SYSTEM_PANE and "motivo" not in SYSTEM_PANE
    for category in (CAT_AGENT, CAT_SYSTEM_MONITOR, CAT_FLOW_MONITOR,
                     CAT_SERVER, CAT_SHELL_RUNNING, CAT_SHELL_IDLE,
                     CAT_EDITOR, CAT_SSH, CAT_OTHER):
        assert category in SYSTEM_PANE


def test_phrase_for_pane_detail_is_optional_and_truncated_to_300():
    fake = _FakeLLM([json.dumps({"frase": "ok"})])
    assert phrase_for_pane(fake, "ctx", "x").detail == ""

    long_detail = "d" * 400
    fake = _FakeLLM([json.dumps({"frase": "ok",
                                 "detalle": long_detail})])
    ph = phrase_for_pane(fake, "ctx", "x")
    assert len(ph.detail) == 300 and ph.detail == "d" * 300


def test_phrase_for_pane_redacts_secret_from_phrase_detail_and_reason():
    token = "ghp_" + "a" * 24
    raw = json.dumps({
        "frase": f"token {token}",
        "detalle": f"usa {token} en el comando",
        "motivo": f"vio {token}",
    })
    fake = _FakeLLM([raw])
    ph = phrase_for_pane(fake, "ctx", "QUIETO")
    assert token not in ph.text and "[REDACTADO]" in ph.text
    assert token not in ph.detail and "[REDACTADO]" in ph.detail
    assert token not in ph.reason and "[REDACTADO]" in ph.reason


def test_summary_for_window_and_fallback():
    reply = json.dumps({
        "resumen": "resumen de la ventana",
        "vinetas": [
            {"pane": 0, "texto": "viñeta del primero"},
            {"pane": 1, "texto": "viñeta del segundo"},
        ],
        "completo": "texto completo de la ventana",
    })
    fake = _FakeLLM([(reply, "srv")])
    ph = summary_for_window(fake, "work", ["pane uno", "pane dos"])
    assert ph.text == "resumen de la ventana"
    assert ph.bullets == ["viñeta del primero", "viñeta del segundo"]
    assert ph.bullet_panes == [0, 1]
    assert ph.full_text == "texto completo de la ventana"
    assert ph.server == "srv" and ph.light is None and ph.error == ""
    system, user, _ = fake.calls[0]
    assert "JSON" in system and "vinetas" in system and "completo" in system
    assert "work" in user and "pane 0: pane uno" in user
    assert "pane 1: pane dos" in user
    assert fallback_summary([("rojo", "ESPERA"), ("verde", "ACTIVO")]) == (
        "2 panes: 1 pide permiso, 1 trabajando")
    assert fallback_summary([]) == "sin panes"


def test_summary_for_window_invalid_json_returns_error_without_retry():
    fake = _FakeLLM([("texto plano, no JSON", "srv")])
    ph = summary_for_window(fake, "work", ["pane uno"])
    assert ph.text == "" and ph.error == "respuesta inválida del LLM"
    assert len(fake.calls) == 1

    bad_pane = json.dumps({
        "resumen": "ok",
        "vinetas": [{"pane": 9, "texto": "fuera de rango"}],
        "completo": "completo",
    })
    fake = _FakeLLM([(bad_pane, "srv")])
    ph = summary_for_window(fake, "work", ["pane uno"])
    assert ph.text == "" and ph.error == "respuesta inválida del LLM"

    no_full = json.dumps({
        "resumen": "ok",
        "vinetas": [{"pane": 0, "texto": "uno"}],
    })
    fake = _FakeLLM([(no_full, "srv")])
    assert summary_for_window(fake, "work", ["pane uno"]).error == (
        "respuesta inválida del LLM")


def test_summary_cut_words_and_limits():
    from hub.tmux.summary import cut_words
    long_line = "uno dos tres cuatro " * 12
    cut = cut_words(long_line, 120)
    assert len(cut) <= 120
    assert long_line.startswith(cut)
    assert long_line[len(cut)] == " "

    many = [{"pane": index, "texto": f"viñeta {index}"}
            for index in range(6)]
    reply = json.dumps({
        "resumen": long_line.strip(),
        "vinetas": many,
        "completo": "x" * 500,
    })
    fake = _FakeLLM([(reply, "srv")])
    ph = summary_for_window(fake, "work", [f"pane {i}" for i in range(6)])
    assert len(ph.text) <= 120 and not ph.text.endswith(" ")
    assert long_line.strip().startswith(ph.text)
    assert len(ph.bullets) == 4
    assert ph.bullet_panes == [0, 1, 2, 3]
    assert len(ph.full_text) <= 400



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


def test_llm_semaforo_is_ignored():
    from hub.tmux.llm import _validated_phrase
    got = _validated_phrase('{"frase": "CPU 40 %", "semaforo": "azul"}')
    assert got is not None and got[0] == "CPU 40 %"
    fake = _FakeLLM(['{"frase": "CPU 40 %", "semaforo": "rojo"}'])
    assert phrase_for_pane(fake, "ctx", "x").light is None


def test_key_env_wins_over_key_file_and_no_key_has_no_header(
        tmp_path, monkeypatch):
    key_path = _key_file(tmp_path, text="TEST_KEY=file-value\n")
    monkeypatch.setenv("ENV_KEY_NAME", "env-value")
    headers_seen = []

    def transport(url, headers, body, timeout):
        headers_seen.append(headers.get("Authorization"))
        return 200, _ok_body("ok")

    client = QwenClient([_server(key_env="ENV_KEY_NAME", key_file=key_path,
                                 key_var="TEST_KEY")], transport=transport)
    client.complete("s", "u")
    monkeypatch.delenv("ENV_KEY_NAME", raising=False)
    client.complete("s", "u")
    client = QwenClient([_server(key_env="MISSING_ENV", key_file="",
                                 key_var="")], transport=transport)
    client.complete("s", "u")
    assert headers_seen == ["Bearer env-value", "Bearer file-value", None]


def test_resolve_key_never_returns_missing_values(monkeypatch):
    monkeypatch.delenv("NO_SUCH_KEY_VAR", raising=False)
    assert resolve_key(_server(key_env="NO_SUCH_KEY_VAR", key_file="",
                               key_var="X")) == ""
    monkeypatch.setenv("NO_SUCH_KEY_VAR", "  spaced  ")
    assert resolve_key(_server(key_env="NO_SUCH_KEY_VAR")) == "spaced"


def test_server_local_vs_cloud_classification():
    local_urls = [
        "http://localhost:11434/v1",
        "http://127.0.0.1:1234/v1",
        "http://10.0.0.5:8000/v1",
        "http://172.16.0.1:8000/v1",
        "http://192.168.1.20:8000/v1",
        "http://100.101.102.103:11434/v1",
        "http://[::1]:11434/v1",
        "http://mac.local:8080/v1",
        "https://box.ts.net/v1",
    ]
    for url in local_urls:
        assert server_is_local(_server(url=url)) is True, url
    assert server_is_local(_server(url="https://api.openai.com/v1")) is False
    assert server_is_local(_server(url="https://openrouter.ai/api/v1")) is False
    assert server_is_local(
        _server(url="https://api.openai.com/v1", local=True)) is True


def test_status_marks_only_cloud_servers():
    client = QwenClient([
        _server("local", "http://localhost:11434/v1"),
        _server("cloud", "https://api.openai.com/v1"),
    ])
    by_name = {s["name"]: s for s in client.status()["servers"]}
    assert by_name["local"]["cloud"] is False
    assert by_name["cloud"]["cloud"] is True


def test_per_server_timeout_and_default_timeout():
    seen = {}

    def transport(url, headers, body, timeout):
        host = url.split("//", 1)[1].split("/", 1)[0]
        seen[host] = timeout
        if host.startswith(("a.", "b.")):
            return 503, b""
        return 200, _ok_body("ok")

    servers = [
        _server("a", "http://a.example/v1", timeout=3),
        _server("b", "http://b.example/v1", timeout=9.5),
        _server("c", "http://c.example/v1"),
    ]
    client = QwenClient(servers, transport=transport, timeout=120)
    assert client.complete("s", "u") == ("ok", "c")
    assert seen == {"a.example": 3.0, "b.example": 9.5, "c.example": 120}


def test_per_server_max_concurrent_overrides_max_per_server():
    import threading
    import time as _time

    lock = threading.Lock()
    inflight = {"s": 0}
    peak = {"s": 0}
    overlap = threading.Event()

    def transport(url, headers, body, timeout):
        with lock:
            inflight["s"] += 1
            peak["s"] = max(peak["s"], inflight["s"])
            if inflight["s"] >= 2:
                overlap.set()
        with lock:
            current = inflight["s"]
        if current == 1:
            overlap.wait(0.5)
        _time.sleep(0.02)
        with lock:
            inflight["s"] -= 1
        return 200, _ok_body("ok")

    server = _server("s", "http://localhost:11434/v1", max_concurrent=2)
    client = QwenClient([server], transport=transport, max_per_server=1)
    threads = [threading.Thread(target=client.complete, args=("s", "u"))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak["s"] == 2
