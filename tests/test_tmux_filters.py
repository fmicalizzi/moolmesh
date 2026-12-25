"""Filters of /api/tmux: shared parse/filter helpers and both HTTP routers."""
import http.client
import http.server
import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from hub import mcp_server
from hub.tmux.filters import filter_document, parse_tmux_filter
from hub.tmux.model import (LIGHTS, LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY,
                            LIGHT_RED, STATE_ACTIVE, STATE_IDLE, STATE_WAITING,
                            HostStatus, PaneRaw, Signals)
from hub.tmux.store import TmuxStore

HOSTS = ["devbox", "far", "laptop"]


def _raw(pid="%1", *, host="devbox", session="lab", window_index=0,
         window_id="@1", pane_index=0, command="claude",
         path="/tmp/acme/widget-services"):
    return PaneRaw(host=host, session=session, window_index=window_index,
                   window_name="work", window_id=window_id, pane_id=pid,
                   pane_index=pane_index, pid=100, command=command, path=path,
                   title="", active=True, dead=False, window_activity=900,
                   width=80, height=24, content="SECRET-SCREEN")


def _signals(state, light, *, changed_at):
    return Signals(state=state, light=light, reasons=["signal"],
                   content_hash="h", changed_at=changed_at, project="acme",
                   private=False, agent=None)


@pytest.fixture
def tmux_db(tmp_path):
    db = tmp_path / "tmux.db"
    store = TmuxStore(db)
    store.save_sweep(
        [HostStatus("devbox", True, "ok", "", scanned_at=995.0),
         HostStatus("laptop", False, "ok", "", scanned_at=994.0),
         HostStatus("far", False, "sin conexión", "ssh timeout",
                    scanned_at=993.0)],
        [(_raw("%1", session="lab", window_id="@1", pane_index=0),
          _signals(STATE_WAITING, LIGHT_RED, changed_at=970.0)),
         (_raw("%2", session="lab", window_id="@1", pane_index=1),
          _signals(STATE_ACTIVE, LIGHT_GREEN, changed_at=990.0)),
         (_raw("%3", session="lab", window_index=1, window_id="@2",
               pane_index=0),
          _signals(STATE_IDLE, LIGHT_AMBER, changed_at=960.0)),
         (_raw("%4", session="lab", window_index=1, window_id="@2",
               pane_index=1),
          _signals(STATE_IDLE, LIGHT_GREY, changed_at=950.0)),
         (_raw("%5", session="quiet", window_index=0, window_id="@3",
               pane_index=0),
          _signals(STATE_IDLE, LIGHT_GREY, changed_at=940.0)),
         (_raw("%6", host="laptop", session="work", window_index=0,
               window_id="@4", pane_index=0),
          _signals(STATE_WAITING, LIGHT_RED, changed_at=965.0))],
        now=1000.0,
    )
    store.close()
    return db


@pytest.fixture
def full_doc(tmux_db):
    return mcp_server._get_tmux_overview(str(tmux_db), now=1000.0)


class DocService:
    def __init__(self, document):
        self._document = document
        self.document_calls = 0

    def document(self):
        self.document_calls += 1
        return self._document


@pytest.fixture(params=["tmux", "dashboard"])
def router(request):
    servers = []

    @contextmanager
    def _start(document):
        service = DocService(document)
        if request.param == "tmux":
            import hub.tmux.http as http_module
            handler = http_module._handler_for(service, "127.0.0.1", None)
        else:
            from hub.dashboard.server import DashboardServer
            handler = DashboardServer._make_handler(
                SimpleNamespace(tmux_service=service))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        try:
            yield port, service
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    try:
        yield _start
    finally:
        for server, thread in servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _pane_keys(document):
    return [pane["key"] for host in document.get("hosts", [])
            for session in host.get("sessions", [])
            for window in session.get("windows", [])
            for pane in window.get("panes", [])]


def _host_names(document):
    return [host["host"] for host in document.get("hosts", [])]


# ── parse_tmux_filter ───────────────────────────────────────────────

def test_parse_empty_query_means_no_filter():
    assert parse_tmux_filter("", HOSTS) == (None, None)
    assert parse_tmux_filter("?", HOSTS) == (None, None)
    assert parse_tmux_filter("&", HOSTS) == (None, None)


@pytest.mark.parametrize("light", LIGHTS)
def test_parse_light_accepts_every_light(light):
    assert parse_tmux_filter(f"light={light}", HOSTS) == ({"light": light},
                                                           None)


def test_parse_attention_truthy_and_falsy_values():
    for raw in ("1", "true", "TRUE", "True"):
        assert parse_tmux_filter(f"attention={raw}", HOSTS) == (
            {"attention": True}, None)
    for raw in ("0", "false", "FALSE"):
        assert parse_tmux_filter(f"attention={raw}", HOSTS) == (
            {"attention": False}, None)


def test_parse_host_and_combination():
    criteria, error = parse_tmux_filter(
        "light=rojo&attention=true&host=devbox", HOSTS)
    assert error is None
    assert criteria == {"light": "rojo", "attention": True,
                        "host": "devbox"}


def test_parse_repeated_parameter_with_same_value_is_accepted():
    assert parse_tmux_filter("light=rojo&light=rojo", HOSTS) == (
        {"light": "rojo"}, None)
    assert parse_tmux_filter("attention=1&attention=true", HOSTS) == (
        {"attention": True}, None)


def test_parse_rejects_unknown_parameter():
    criteria, error = parse_tmux_filter("foo=1", HOSTS)
    assert criteria is None
    assert error["param"] == "foo"
    assert error["accepted"] == ["light", "attention", "host"]
    assert "foo" in error["error"]
    criteria, error = parse_tmux_filter("light=rojo&foo=1", HOSTS)
    assert criteria is None and error["param"] == "foo"


def test_parse_rejects_invalid_values_with_accepted_list():
    criteria, error = parse_tmux_filter("light=azul", HOSTS)
    assert criteria is None
    assert error["param"] == "light"
    assert error["accepted"] == list(LIGHTS)
    assert "azul" in error["error"]

    criteria, error = parse_tmux_filter("attention=yes", HOSTS)
    assert criteria is None
    assert error["param"] == "attention"
    assert error["accepted"] == ["1", "true", "0", "false"]

    criteria, error = parse_tmux_filter("attention=", HOSTS)
    assert criteria is None and error["param"] == "attention"


def test_parse_rejects_conflicting_repeated_parameter():
    criteria, error = parse_tmux_filter("light=rojo&light=ambar", HOSTS)
    assert criteria is None
    assert error["param"] == "light"
    assert error["accepted"] == list(LIGHTS)
    criteria, error = parse_tmux_filter("attention=1&attention=0", HOSTS)
    assert criteria is None and error["param"] == "attention"
    criteria, error = parse_tmux_filter("host=devbox&host=laptop", HOSTS)
    assert criteria is None
    assert error["param"] == "host"
    assert error["accepted"] == HOSTS


def test_parse_rejects_unknown_host_with_valid_hosts():
    criteria, error = parse_tmux_filter("host=nope", HOSTS)
    assert criteria is None
    assert error["param"] == "host"
    assert error["accepted"] == HOSTS
    assert "nope" in error["error"]


def test_parse_unknown_host_without_hosts_has_empty_accepted():
    criteria, error = parse_tmux_filter("host=nope", [])
    assert criteria is None
    assert error["param"] == "host"
    assert error["accepted"] == []


# ── filter_document ─────────────────────────────────────────────────

@pytest.mark.parametrize("light,expected", [
    (LIGHT_RED, {"devbox/%1", "laptop/%6"}),
    (LIGHT_AMBER, {"devbox/%3"}),
    (LIGHT_GREEN, {"devbox/%2"}),
    (LIGHT_GREY, {"devbox/%4", "devbox/%5"}),
])
def test_filter_document_filters_by_light_and_prunes(full_doc, light,
                                                      expected):
    filtered = filter_document(full_doc, light=light)
    assert set(_pane_keys(filtered)) == expected
    assert all("far" != host for host in _host_names(filtered))
    for host in filtered["hosts"]:
        assert host["sessions"]
        for session in host["sessions"]:
            assert session["windows"]
            for window in session["windows"]:
                assert window["panes"]
                assert all(pane["light"] == light for pane in window["panes"])
    assert filtered["counts"] == full_doc["counts"]


def test_filter_document_attention_keeps_red_and_amber(full_doc):
    filtered = filter_document(full_doc, attention=True)
    assert set(_pane_keys(filtered)) == {
        "devbox/%1", "devbox/%3", "laptop/%6"}
    assert _host_names(filtered) == ["devbox", "laptop"]
    assert full_doc["hosts"][0]["sessions"][0]["windows"][0]["panes"]
    assert filtered["counts"] == full_doc["counts"]


def test_filter_document_attention_and_light_are_combined_with_and(full_doc):
    red = filter_document(full_doc, light=LIGHT_RED, attention=True)
    assert set(_pane_keys(red)) == {"devbox/%1", "laptop/%6"}
    amber = filter_document(full_doc, light=LIGHT_AMBER, attention=True)
    assert set(_pane_keys(amber)) == {"devbox/%3"}
    none_left = filter_document(full_doc, light=LIGHT_GREEN, attention=True)
    assert _pane_keys(none_left) == []
    assert none_left["hosts"] == []


def test_filter_document_by_host(full_doc):
    devbox = filter_document(full_doc, host="devbox")
    assert _host_names(devbox) == ["devbox"]
    assert set(_pane_keys(devbox)) == {
        "devbox/%1", "devbox/%2", "devbox/%3", "devbox/%4", "devbox/%5"}
    laptop = filter_document(full_doc, host="laptop")
    assert _host_names(laptop) == ["laptop"]
    assert _pane_keys(laptop) == ["laptop/%6"]
    assert devbox["counts"] == full_doc["counts"]


def test_filter_document_prune_hosts_flag_and_recount(full_doc):
    kept = filter_document(full_doc, attention=True, prune_hosts=False)
    assert _host_names(kept) == ["devbox", "far", "laptop"]
    assert next(h for h in kept["hosts"]
                if h["host"] == "far")["sessions"] == []
    recounted = filter_document(full_doc, attention=True,
                                prune_hosts=False, recount=True)
    assert recounted["counts"] == {"rojo": 2, "ambar": 1, "verde": 0,
                                   "gris": 0}
    assert next(h for h in recounted["hosts"]
                if h["host"] == "far")["sessions"] == []


def test_filter_document_does_not_mutate_original(full_doc):
    before = json.dumps(full_doc, sort_keys=True)
    filter_document(full_doc, light=LIGHT_RED, attention=True, host="devbox")
    assert json.dumps(full_doc, sort_keys=True) == before


# ── HTTP routers ────────────────────────────────────────────────────

def test_no_parameters_returns_service_document_unchanged(router, full_doc):
    with router(full_doc) as (port, _service):
        for path in ("/api/tmux", "/api/tmux?"):
            status, headers, body = _get(port, path)
            assert status == 200
            assert "application/json" in headers["content-type"]
            data = json.loads(body)
            assert data == full_doc
            assert "filter" not in data


@pytest.mark.parametrize("query,expected_panes,expected_hosts", [
    ("light=rojo", {"devbox/%1", "laptop/%6"}, ["devbox", "laptop"]),
    ("light=ambar", {"devbox/%3"}, ["devbox"]),
    ("light=verde", {"devbox/%2"}, ["devbox"]),
    ("light=gris", {"devbox/%4", "devbox/%5"}, ["devbox"]),
    ("attention=1", {"devbox/%1", "devbox/%3", "laptop/%6"},
     ["devbox", "laptop"]),
    ("attention=true", {"devbox/%1", "devbox/%3", "laptop/%6"},
     ["devbox", "laptop"]),
    ("host=devbox", {"devbox/%1", "devbox/%2", "devbox/%3", "devbox/%4",
                     "devbox/%5"}, ["devbox"]),
    ("host=laptop", {"laptop/%6"}, ["laptop"]),
    ("light=rojo&attention=1&host=devbox", {"devbox/%1"}, ["devbox"]),
    ("light=ambar&attention=1", {"devbox/%3"}, ["devbox"]),
    ("light=verde&attention=1", set(), []),
    ("host=laptop&light=rojo&attention=true", {"laptop/%6"}, ["laptop"]),
])
def test_http_filters_prune_and_keep_global_counts(router, full_doc, query,
                                                    expected_panes,
                                                    expected_hosts):
    with router(full_doc) as (port, _service):
        status, headers, body = _get(port, f"/api/tmux?{query}")
        assert status == 200
        assert "application/json" in headers["content-type"]
        data = json.loads(body)
        assert set(_pane_keys(data)) == expected_panes
        assert _host_names(data) == expected_hosts
        assert data["counts"] == full_doc["counts"]
        for host in data["hosts"]:
            for session in host["sessions"]:
                assert session["windows"]
                for window in session["windows"]:
                    assert window["panes"]


def test_http_attention_zero_is_no_filter_but_echoes_filter(router, full_doc):
    with router(full_doc) as (port, _service):
        status, _headers, body = _get(port, "/api/tmux?attention=0")
        assert status == 200
        data = json.loads(body)
        assert set(_pane_keys(data)) == set(_pane_keys(full_doc))
        assert data["counts"] == full_doc["counts"]
        assert data["filter"] == {"attention": False}


def test_http_filter_echo_is_normalized(router, full_doc):
    with router(full_doc) as (port, _service):
        status, _headers, body = _get(
            port, "/api/tmux?attention=TRUE&host=devbox&light=rojo")
        assert status == 200
        data = json.loads(body)
        assert data["filter"] == {"light": "rojo", "attention": True,
                                  "host": "devbox"}
        status, _headers, body = _get(port, "/api/tmux?light=rojo&light=rojo")
        assert status == 200
        assert json.loads(body)["filter"] == {"light": "rojo"}


@pytest.mark.parametrize("query,param,accepted", [
    ("light=azul", "light", list(LIGHTS)),
    ("attention=yes", "attention", ["1", "true", "0", "false"]),
    ("foo=1", "foo", ["light", "attention", "host"]),
    ("light=rojo&foo=1", "foo", ["light", "attention", "host"]),
    ("light=rojo&light=ambar", "light", list(LIGHTS)),
    ("attention=1&attention=0", "attention", ["1", "true", "0", "false"]),
    ("host=nope", "host", HOSTS),
    ("host=devbox&host=laptop", "host", HOSTS),
])
def test_http_400_errors_for_both_routers(router, full_doc, query, param,
                                          accepted):
    with router(full_doc) as (port, _service):
        status, headers, body = _get(port, f"/api/tmux?{query}")
        assert status == 400
        assert "application/json" in headers["content-type"]
        data = json.loads(body)
        assert set(data) == {"error", "param", "accepted"}
        assert data["param"] == param
        assert data["accepted"] == accepted
        assert isinstance(data["error"], str) and data["error"]
        assert set(data) == {"error", "param", "accepted"}


def test_http_attention_matches_mcp_only_attention_pane_keys(router,
                                                              tmux_db,
                                                              full_doc):
    mcp_filtered = mcp_server._get_tmux_overview(
        str(tmux_db), only_attention=True, now=1000.0)
    with router(full_doc) as (port, _service):
        status, _headers, body = _get(port, "/api/tmux?attention=1")
        assert status == 200
        http_filtered = json.loads(body)
    assert set(_pane_keys(http_filtered)) == set(_pane_keys(mcp_filtered))
    assert http_filtered["counts"] == full_doc["counts"]


def test_dashboard_disabled_returns_404_with_query():
    from hub.dashboard.server import DashboardServer

    handler = DashboardServer._make_handler(
        SimpleNamespace(tmux_service=None))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, _ = _get(port, "/api/tmux?light=rojo")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
