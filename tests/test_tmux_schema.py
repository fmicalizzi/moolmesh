"""hub.tmux.schema: the /api/tmux JSON Schema, its endpoint and schema_url."""
import http.client
import http.server
import json
import threading
from pathlib import Path
from types import SimpleNamespace

from hub.tmux import attention as attention_module
from hub.tmux import http as http_module
from hub.tmux import model as model_module
from hub.tmux.model import api_document
from hub.tmux.schema import api_schema

FIXTURES = Path(__file__).parent / "fixtures" / "tmux"


def _check_type(value, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "null":
        return value is None
    raise AssertionError(f"unsupported schema type {kind!r}")


def validate(instance, schema: dict, path: str = "$") -> list[str]:
    """Mini validator: types, const, enum, required, properties and items."""
    errors: list[str] = []
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, "
                      f"got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in {schema['enum']!r}")
    if "type" in schema:
        kinds = (schema["type"] if isinstance(schema["type"], list)
                 else [schema["type"]])
        if not any(_check_type(instance, kind) for kind in kinds):
            errors.append(f"{path}: expected {kinds}, "
                          f"got {type(instance).__name__}")
            return errors
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required {key!r}")
        for key, sub in schema.get("properties", {}).items():
            if key in instance:
                errors.extend(validate(instance[key], sub, f"{path}.{key}"))
    if isinstance(instance, list) and "items" in schema:
        for index, item in enumerate(instance):
            errors.extend(validate(item, schema["items"],
                                   f"{path}[{index}]"))
    return errors


def _node(schema: dict, *path: str) -> dict:
    node = schema
    for step in path:
        if step == "[]":
            node = node["items"]
        else:
            node = node["properties"][step]
    return node


def test_api_schema_validates_the_api_sample_fixture():
    schema = api_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "/api/tmux/schema"
    sample = json.loads(
        (FIXTURES / "api_sample.json").read_text(encoding="utf-8"))
    assert validate(sample, schema) == []
    assert sample["schema_url"] == "/api/tmux/schema"
    assert sample["version"] == 1
    assert "filter" not in sample
    assert "filter" in schema["properties"]
    assert "filter" not in schema["required"]


def test_api_schema_enums_come_from_the_code_constants():
    schema = api_schema()
    pane = _node(schema, "hosts", "[]", "sessions", "[]", "windows", "[]",
                 "panes", "[]")
    window = _node(schema, "hosts", "[]", "sessions", "[]", "windows", "[]")
    agent = _node(schema, "hosts", "[]", "sessions", "[]", "windows", "[]",
                  "panes", "[]", "agent")
    host = _node(schema, "hosts", "[]")

    assert pane["properties"]["state"]["enum"] == list(model_module.STATES)
    assert pane["properties"]["light"]["enum"] == list(model_module.LIGHTS)
    assert pane["properties"]["category"]["enum"] == list(
        model_module.CATEGORIES)
    assert pane["properties"]["role_label"]["type"] == "string"
    assert "role_label" in pane["required"]
    assert set(pane["properties"]["attention"]["enum"]) == {
        attention_module.ATT_NEEDS, attention_module.ATT_REVIEW,
        attention_module.ATT_NONE}
    assert set(pane["properties"]["activity"]["enum"]) == {
        attention_module.ACT_WORKING, attention_module.ACT_IDLE,
        attention_module.ACT_DEAD}

    window_colours = {model_module.LIGHT_GREEN, model_module.LIGHT_AMBER,
                      model_module.LIGHT_GREY}
    assert set(window["properties"]["light"]["enum"]) == window_colours
    assert set(window["properties"]["activity"]["enum"]) == window_colours
    assert set(window["properties"]["dots"]["items"]["enum"]) == set(
        model_module.LIGHTS)
    # The pane and window vocabularies for activity are different.
    assert set(pane["properties"]["activity"]["enum"]).isdisjoint(
        window["properties"]["activity"]["enum"])
    assert set(agent["properties"]["confidence"]["enum"]) == {
        "exacto", "probable"}
    assert set(host["properties"]["status"]["enum"]) == {
        "ok", "sin conexión", "sin sesiones", "sin tmux"}


def test_api_schema_covers_every_code_enum_value():
    schema = api_schema()
    pane = _node(schema, "hosts", "[]", "sessions", "[]", "windows", "[]",
                 "panes", "[]")
    window = _node(schema, "hosts", "[]", "sessions", "[]", "windows", "[]")
    checks = [
        (model_module.STATES, pane["properties"]["state"]["enum"]),
        (model_module.LIGHTS, pane["properties"]["light"]["enum"]),
        (model_module.CATEGORIES, pane["properties"]["category"]["enum"]),
        ((attention_module.ATT_NEEDS, attention_module.ATT_REVIEW,
          attention_module.ATT_NONE),
         pane["properties"]["attention"]["enum"]),
        ((attention_module.ACT_WORKING, attention_module.ACT_IDLE,
          attention_module.ACT_DEAD),
         pane["properties"]["activity"]["enum"]),
        ((model_module.LIGHT_GREEN, model_module.LIGHT_AMBER,
          model_module.LIGHT_GREY),
         window["properties"]["activity"]["enum"]),
    ]
    for values, enum in checks:
        for value in values:
            assert value in enum


def test_api_document_adds_schema_url_and_keeps_version_1():
    doc = api_document([], [], {}, {}, 1.0)
    assert doc["version"] == 1
    assert doc["schema_url"] == "/api/tmux/schema"


def _get(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body
    finally:
        conn.close()


def test_standalone_server_serves_schema_endpoint():
    handler = http_module._handler_for(SimpleNamespace(), "127.0.0.1", None)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/api/tmux/schema", "/api/tmux/schema?",
                     "/api/tmux/schema?x=1"):
            status, headers, body = _get(port, path)
            assert status == 200
            assert "application/json" in headers["content-type"]
            assert json.loads(body) == api_schema()
    finally:
        server.shutdown()
        server.server_close()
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


def test_dashboard_serves_schema_only_when_tmux_is_enabled():
    port, thread, server = _start_dashboard_handler(None)
    try:
        status, _, _ = _get(port, "/api/tmux/schema")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    port, thread, server = _start_dashboard_handler(SimpleNamespace())
    try:
        for path in ("/api/tmux/schema", "/api/tmux/schema?",
                     "/api/tmux/schema?x=1"):
            status, headers, body = _get(port, path)
            assert status == 200
            assert "application/json" in headers["content-type"]
            assert json.loads(body) == api_schema()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
