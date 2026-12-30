"""TmuxService: attention, muted windows, private phrases, errors, summaries."""
import hashlib
import threading
import time
from types import SimpleNamespace

import pytest

import hub.tmux.service as service_module
from hub.cache.event_store import EventStore
from hub.config import HubConfig, masked_label
from hub.tmux.model import (CAT_AGENT, CAT_SERVER, LIGHT_AMBER, LIGHT_GREEN,
                            LIGHT_GREY,
                            LIGHT_RED, STATE_ACTIVE, STATE_IDLE, STATE_WAITING,
                            AgentLink, HostStatus, PaneRaw, Phrase, Signals)
from hub.tmux.service import TmuxService
from hub.tmux.store import TmuxStore
from hub.tmux.http import activity_payload



def _raw(pid="%1", host="devbox", session="lab", widx=0, wname="w",
         pidx=0, command="claude",
         path="/tmp/globex/widget-services", content="screen content",
         title="", procs=None):
    raw = PaneRaw(host=host, session=session, window_index=widx,
                  window_name=wname, window_id="@1", pane_id=pid,
                  pane_index=pidx, pid=100, command=command, path=path,
                  title=title, active=True, dead=False, window_activity=1000,
                  width=80, height=24, content=content)
    raw.procs = list(procs or [])
    return raw


class Clock:
    def __init__(self, now=5000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeContext:
    def __init__(self):
        self.build_calls = []
        self.tail_calls = []

    def build(self, content, agent_text="", max_chars=6000,
              agent_max_chars=3000):
        self.build_calls.append({
            "content": content, "agent_text": agent_text,
            "max_chars": max_chars, "agent_max_chars": agent_max_chars})
        return f"CTX|{content}|{agent_text}"

    def tail_lines(self, content, n=40):
        self.tail_calls.append((content, n))
        return [line for line in content.splitlines() if line][-n:]


class FakeLLM:
    def __init__(self, phrase_fn=None, summary_fn=None, fallback_text="fallback"):
        self.phrase_calls = []
        self.summary_calls = []
        self.fallback_calls = []
        self.phrase_fn = phrase_fn or (
            lambda client, ctx, summary: Phrase("frase", generated_at=5.0))
        self.summary_fn = summary_fn
        self.fallback_text = fallback_text

    def phrase_for_pane(self, client, context_text, signals_summary,
                        category="otro", kind=None, conversation=None):
        if kind is not None:
            category = kind
        self.phrase_calls.append((client, context_text, signals_summary,
                                  category))
        return self.phrase_fn(client, context_text, signals_summary)

    def summary_for_window(self, client, window_name, pane_phrases,
                           conversation=None):
        self.summary_calls.append((client, window_name, pane_phrases))
        if self.summary_fn is not None:
            return self.summary_fn(client, window_name, pane_phrases)
        return Phrase("resumen", generated_at=6.0)

    def fallback_summary(self, pane_states):
        self.fallback_calls.append(pane_states)
        return self.fallback_text


def _scheduler_module(planned_fn=None):
    state = {"instances": []}

    class Scheduler:
        def __init__(self, client, max_per_server=2, jitter=2.0):
            self.client = client
            self.max_per_server = max_per_server
            self.jitter = jitter
            self.plan_calls = []
            self.run_calls = []
            state["instances"].append(self)

        def plan(self, items):
            self.plan_calls.append(list(items))
            if planned_fn is not None:
                return planned_fn(items)
            return [item[0] for item in items]

        def run(self, jobs):
            self.run_calls.append(dict(jobs))
            return {key: fn() for key, fn in jobs}

    return SimpleNamespace(Scheduler=Scheduler), state


class FakeClient:
    def __init__(self):
        self.status_calls = 0

    def status(self):
        self.status_calls += 1
        return {"servers": [{"name": "fake"}], "requests_per_min": 7.5}


class RecordingClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.complete_calls = []

    def complete(self, system, user, max_tokens=200):
        self.complete_calls.append((system, user))
        return '{"frase": "resumen", "semaforo": "gris"}', "fake"


class FakeCollector:
    def __init__(self, local=(), remotes=None):
        self.local = list(local)
        self.remotes = remotes or {}
        self.local_calls = []
        self.remote_calls = []

    def collect_local(self, host, lines):
        self.local_calls.append((host, lines))
        return HostStatus(host, True, "ok", "", scanned_at=10.0), list(self.local)

    def collect_remote(self, host, lines, ssh_options):
        self.remote_calls.append((host, lines, ssh_options))
        if host in self.remotes:
            return self.remotes[host]
        return HostStatus(host, False, "sin conexión", "timeout",
                          scanned_at=11.0), []


def _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler):
    monkeypatch.setattr(service_module, "context", fake_context)
    monkeypatch.setattr(service_module, "llm", fake_llm)
    monkeypatch.setattr(service_module, "scheduler", fake_scheduler)


def test_local_and_remote_sweeps_keep_hosts_separate(tmp_path, monkeypatch):
    config = HubConfig(tmux_capture_lines=77, tmux_ssh_options=["-p", "2222"],
                       tmux_dashboard_url="http://dash.example")
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        agent_map = {"%1": AgentLink("claude", "sess-1", "name", "busy")}
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: agent_map)
        remote_ok = (
            HostStatus("up", False, "ok", "", scanned_at=12.0),
            [_raw("%1", host="up", session="far", command="bash",
                  path="/tmp/initech/app")])
        collector = FakeCollector(
            local=[_raw("%1")],
            remotes={"up": remote_ok})
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=Clock())
        service.sweep_local()
        service.sweep_remote("down")
        service.sweep_remote("up")

        assert collector.local_calls == [("devbox", 77)]
        assert collector.remote_calls == [
            ("down", 77, ["-p", "2222"]), ("up", 77, ["-p", "2222"])]
        doc = service.document()
        hosts = {h["host"]: h for h in doc["hosts"]}
        assert hosts["devbox"]["status"] == "ok"
        assert hosts["down"]["status"] == "sin conexión"
        assert hosts["down"]["error"] == "timeout"
        assert hosts["up"]["status"] == "ok"
        panes = {p["key"]: p for h in doc["hosts"]
                 for s in h["sessions"] for w in s["windows"]
                 for p in w["panes"]}
        assert set(panes) == {"devbox/%1", "up/%1"}
        assert panes["devbox/%1"]["agent"]["session_id"] == "sess-1"
        assert panes["up/%1"]["agent"] is None
        assert doc["llm"] == {"servers": [], "queue": 0,
                              "requests_per_min": 0}

        stored_hosts, stored_views = store.load_views()
        assert {h.host for h in stored_hosts} == {"devbox", "down", "up"}
        assert {v.raw.key for v in stored_views} == {"devbox/%1", "up/%1"}
    finally:
        store.close()


def test_private_phrase_skips_llm(tmp_path, monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        fake_llm = FakeLLM()
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[
            _raw("%1", path="/home/u/acme/secret", content="PANTALLA-SECRETA")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(9000.0))
        service.sweep_local()
        doc = service.document()
        pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["private"] is True and pane["project"] == ""
        service.refresh_phrases()

        assert fake_llm.phrase_calls == []
        assert fake_context.build_calls == []
        saved = store.load_phrases()["devbox/%1"]
        assert saved.text == (
            "claude quieto hace 1 min (contenido oculto por privacidad)")
        assert saved.light is None
        assert saved.generated_at == 9000.0
        assert saved.content_hash == hashlib.sha1(
            b"PANTALLA-SECRETA").hexdigest()
        assert "PANTALLA-SECRETA" not in saved.text
        assert service.pane_tail("devbox/%1") == {
            "key": "devbox/%1", "private": True}
        # The summary still covers the window.
        assert fake_llm.summary_calls
        assert store.load_summaries()["devbox/lab/@1"].text == "resumen"
    finally:
        store.close()


def test_error_with_empty_text_preserves_previous_phrase(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        state = {"fn": lambda c, ctx, s: Phrase(
            "trabajando", light=LIGHT_GREEN, reason="ok", generated_at=44.0,
            server="srv", content_hash="hash-x")}
        fake_llm = FakeLLM(phrase_fn=lambda c, ctx, s: state["fn"](c, ctx, s))
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[_raw("%1")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock())
        service.sweep_local()
        service.refresh_phrases()
        first = store.load_phrases()["devbox/%1"]
        assert first.text == "trabajando" and first.light == LIGHT_GREEN

        state["fn"] = lambda c, ctx, s: Phrase(
            text="", light=LIGHT_RED, error="timeout")
        service.refresh_phrases()
        second = store.load_phrases()["devbox/%1"]
        assert second.text == "trabajando"
        assert second.light == LIGHT_GREEN
        assert second.reason == "ok"
        assert second.generated_at == 44.0
        assert second.server == "srv"
        assert second.content_hash == first.content_hash  # the screen the kept phrase came from
        assert second.error == "timeout"
    finally:
        store.close()


def test_context_agent_text_and_signals_summary(tmp_path, monkeypatch):
    config = HubConfig(tmux_max_chars=1234, tmux_agent_max_chars=567)
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        fake_llm = FakeLLM()
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {"%1": AgentLink(
                                "claude", "sess-1", "name", "busy")})
        last_calls = []

        def fake_last_messages(session_id, db_path, max_chars=3000):
            last_calls.append((session_id, db_path, max_chars))
            return "AGENT-TEXT"

        monkeypatch.setattr(service_module, "last_messages", fake_last_messages)
        remote_ok = (
            HostStatus("up", False, "ok", "", scanned_at=12.0),
            [_raw("%1", host="up", session="far")])
        collector = FakeCollector(local=[_raw("%1", command="claude")],
                                  remotes={"up": remote_ok})
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock())
        service.sweep_local()
        service.sweep_remote("up")
        service.refresh_phrases()

        assert len(last_calls) == 1
        assert last_calls[0][0] == "sess-1" and last_calls[0][2] == 567
        assert fake_context.build_calls[0]["agent_text"] == "AGENT-TEXT"
        assert fake_context.build_calls[0]["max_chars"] == 1234
        assert fake_context.build_calls[0]["agent_max_chars"] == 567
        remote_builds = [call for call in fake_context.build_calls
                         if call["content"] == "screen content"]
        assert any(call["agent_text"] == "" for call in remote_builds)
        summaries = [call[2] for call in fake_llm.phrase_calls]
        assert all("comando=" in s and "estado=" in s and "luz=" in s
                   and "motivos=" in s for s in summaries)
        assert all("ubicación=" in s and "categoría=" in s for s in summaries)
        categories = {call[3] for call in fake_llm.phrase_calls}
        assert "agente" in categories
    finally:
        store.close()


def test_summary_fallback_when_llm_fails(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()

        def boom(client, window_name, pane_phrases):
            raise RuntimeError("llm down")

        fake_llm = FakeLLM(summary_fn=boom, fallback_text="resumen fallback")
        fake_llm.LLMUnavailable = RuntimeError  # the real module raises LLMUnavailable
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[_raw("%1")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock())
        service.sweep_local()
        service.refresh_phrases()
        saved = store.load_summaries()["devbox/lab/@1"]
        assert saved.text == "resumen fallback"
        assert fake_llm.fallback_calls
        # First sight of a quiet agent: no finish was seen, so it is grey.
        assert fake_llm.fallback_calls[0] == [(STATE_IDLE, LIGHT_GREY)]
    finally:
        store.close()


def test_pane_tail_and_document_queue(tmp_path, monkeypatch):
    config = HubConfig(tmux_dashboard_url="http://dash.example",
                       tmux_max_per_server=3)
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        fake_llm = FakeLLM()
        fake_scheduler, sched_state = _scheduler_module(
            planned_fn=lambda items: [items[0][0]])
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[
            _raw("%1", content="line one\nline two\nline three"),
            _raw("%2", pidx=1, content="other")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(777.0))
        service.sweep_local()
        service.refresh_phrases()

        scheduler = sched_state["instances"][0]
        assert scheduler.max_per_server == 3 and scheduler.jitter == 2.0
        doc = service.document()
        assert doc["generated_at"] == 777.0
        assert doc["llm"] == {"servers": [{"name": "fake"}],
                              "queue": 1, "requests_per_min": 7.5}
        pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert "agent_url" not in pane  # the URL only appears when an agent exists

        tail = service.pane_tail("devbox/%1")
        assert tail["key"] == "devbox/%1"
        assert tail["lines"] == ["line one", "line two", "line three"]
        assert fake_context.tail_calls[-1] == (
            "line one\nline two\nline three", 40)
        assert service.pane_tail("nope/%9") == {
            "key": "nope/%9", "error": "pane desconocido"}
    finally:
        store.close()


def test_agent_url_uses_configured_base(tmp_path, monkeypatch):
    config = HubConfig(tmux_dashboard_url="http://dash.example")
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {"%1": AgentLink(
                                "claude", "sess-1", "name", "busy")})
        collector = FakeCollector(local=[_raw("%1")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=Clock())
        service.sweep_local()
        doc = service.document()
        pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["agent"]["url"] == "http://dash.example/?session=sess-1"
    finally:
        store.close()


def test_private_phrase_three_forms_with_fake_clock(tmp_path, monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {"%1": AgentLink("claude", "sess-1", "", "")})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        clock = Clock(1000.0)
        collector = FakeCollector(local=[
            _raw("%1", path="/home/u/acme/secret", content="esc to interrupt"),
            _raw("%2", pidx=1, command="bash", path="/home/u/acme/other",
                 content="listo"),
        ])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        service.sweep_local()

        clock.now = 1300.0
        service.sweep_local()
        service.refresh_phrases()
        phrases = store.load_phrases()
        assert phrases["devbox/%1"].text == (
            "Claude trabajando hace 5 min (contenido oculto por privacidad)")
        assert phrases["devbox/%2"].text == (
            "bash quieto hace 1 min (contenido oculto por privacidad)")

        collector.local = [
            _raw("%1", path="/home/u/acme/secret", content="listo"),
            _raw("%2", pidx=1, command="bash", path="/home/u/acme/other",
                 content="listo"),
        ]
        clock.now = 1540.0
        service.sweep_local()
        clock.now = 1660.0
        service.sweep_local()
        service.refresh_phrases()
        phrases = store.load_phrases()
        assert phrases["devbox/%1"].text == (
            "Claude trabajó 9 min, quieto hace 2 min "
            "(contenido oculto por privacidad)")
    finally:
        store.close()


def test_private_phrase_appends_session_counts_from_events_db(tmp_path,
                                                              monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny))
    events_db = tmp_path / "events.db"
    events = EventStore(db_path=events_db)
    try:
        for i, tool in enumerate([None, "Bash", "Read", ""]):
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "assistant",
                "timestamp": f"2026-01-01T00:00:0{i}Z",
                "session_id": "sess-1", "summary": f"event {i}",
                "tool_name": tool,
            })
        events.store({
            "provider": "claude", "project": "widget-services",
            "event_type": "assistant", "timestamp": "2026-01-01T00:00:09Z",
            "session_id": "other", "summary": "other", "tool_name": "Bash",
        })
    finally:
        events.close()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {"%1": AgentLink("claude", "sess-1", "", "")})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: events_db)
        collector = FakeCollector(local=[
            _raw("%1", path="/home/u/acme/secret", content="listo")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(5000.0))
        service.sweep_local()
        service.refresh_phrases()
        saved = store.load_phrases()["devbox/%1"]
        assert saved.text == (
            "Claude quieto hace 1 min (contenido oculto por privacidad)"
            " · 4 mensajes, 2 herramientas")
        assert "listo" not in saved.text
    finally:
        store.close()


def test_private_pane_content_never_reaches_llm_client(tmp_path, monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        client = RecordingClient()

        def summary_fn(c, window_name, pane_phrases):
            c.complete("resumen", f"{window_name}: {pane_phrases}")
            return Phrase("resumen", generated_at=6.0)

        fake_llm = FakeLLM(summary_fn=summary_fn)
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        secret = "PANTALLA-SECRETA"
        collector = FakeCollector(local=[
            _raw("%1", path="/home/u/acme/secret", content=secret)])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=client,
                              clock=Clock(9000.0))
        service.sweep_local()
        service.refresh_phrases()

        assert fake_llm.phrase_calls == []
        assert fake_context.build_calls == []
        assert client.complete_calls
        blob = repr(client.complete_calls) + repr(fake_llm.summary_calls)
        assert secret not in blob
        assert "contenido oculto por privacidad" in blob
    finally:
        store.close()


def test_signals_summary_includes_kind_and_location(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_llm = FakeLLM()
        _patch_modules(monkeypatch, FakeContext(), fake_llm,
                       _scheduler_module()[0])

        class FakeTracker:
            def __init__(self, *args, **kwargs):
                pass

            def update(self, raws, agents):
                return {
                    raw.key: Signals(
                        state=STATE_ACTIVE, light=LIGHT_GREEN,
                        reasons=["trabajando"], content_hash="h",
                        changed_at=1.0, project="acme",
                        location="proyecto acme")
                    for raw in raws
                }

        monkeypatch.setattr(service_module, "SignalTracker", FakeTracker)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[
            _raw("%1", command="htop", path="/tmp/acme/widget-services")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(5000.0))
        service.sweep_local()
        service.refresh_phrases()
        _client, _ctx, summary, category = fake_llm.phrase_calls[0]
        assert category == "monitor_sistema"
        assert "categoría=monitor_sistema" in summary
        assert "ubicación=proyecto acme" in summary
    finally:
        store.close()


def test_shell_inactiva_phrase_is_programmatic(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        fake_llm = FakeLLM()
        _patch_modules(monkeypatch, fake_context, fake_llm,
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[
            _raw("%1", command="bash",
                 path="/tmp/globex/widget-services", content="user@host:~$ "),
            _raw("%2", pidx=1, command="zsh", path="", content="prompt $ "),
        ])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(9000.0))
        service.sweep_local()
        service.refresh_phrases()

        assert fake_llm.phrase_calls == []
        assert fake_context.build_calls == []
        phrases = store.load_phrases()
        first = phrases["devbox/%1"]
        assert first.text == "shell · /tmp"
        assert first.light is None and first.generated_at == 9000.0
        assert first.content_hash == hashlib.sha1(
            b"user@host:~$ ").hexdigest()
        assert phrases["devbox/%2"].text == "shell"
        _, views = store.load_views()
        assert {v.signals.category for v in views} == {"shell_inactiva"}
    finally:
        store.close()


def test_llm_category_correction_cached_and_discarded(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        state = {"category": "agente"}

        def phrase_fn(client, ctx, summary):
            phrase = Phrase(f"frase {state['category']}", light=LIGHT_GREEN,
                            generated_at=5000.0)
            phrase.llm_category = state["category"]
            return phrase

        fake_llm = FakeLLM(phrase_fn=phrase_fn)
        _patch_modules(monkeypatch, fake_context, fake_llm,
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        collector = FakeCollector(local=[
            _raw("%1", command="bash", procs=["bash", "sleep"],
                 content="trabajando")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(1000.0))
        service.sweep_local()
        service.refresh_phrases()
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == "agente"
        saved = store.load_phrases()["devbox/%1"]
        assert saved.llm_category == "agente"
        assert saved.llm_category_cmd == "bash|bash,sleep"

        state["category"] = ""
        service.refresh_phrases()
        saved = store.load_phrases()["devbox/%1"]
        assert saved.llm_category == "agente"
        assert saved.llm_category_cmd == "bash|bash,sleep"
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == "agente"

        collector.local = [
            _raw("%1", command="bash", procs=["bash", "tail"],
                 content="trabajando")]
        service.sweep_local()
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == "servidor"
        service.refresh_phrases()
        saved = store.load_phrases()["devbox/%1"]
        assert saved.llm_category == "" and saved.llm_category_cmd == ""
        _, views = store.load_views()
        assert views[0].signals.category == CAT_SERVER

        state["category"] = "agente"
        collector.local = [
            _raw("%1", command="bash", procs=["bash", "sleep"],
                 content="trabajando")]
        service.sweep_local()
        service.refresh_phrases()
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == "agente"
        collector.local = [
            _raw("%1", command="htop", procs=[], content="trabajando")]
        service.sweep_local()
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == "monitor_sistema"
    finally:
        store.close()


def test_llm_category_correction_survives_restart(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        def phrase_fn(client, ctx, summary):
            phrase = Phrase("corregida", light=LIGHT_GREEN, generated_at=1.0)
            phrase.llm_category = "agente"
            return phrase

        _patch_modules(monkeypatch, FakeContext(),
                       FakeLLM(phrase_fn=phrase_fn), _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        raw = _raw("%1", command="bash", procs=["bash", "sleep"],
                   content="trabajando")
        collector = FakeCollector(local=[raw])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(1000.0))
        service.sweep_local()
        service.refresh_phrases()
        assert store.load_phrases()["devbox/%1"].llm_category == "agente"

        restarted = TmuxService(config, store=store, local_host="devbox",
                                collector=collector, llm_client=FakeClient(),
                                clock=Clock(2000.0))
        restarted.sweep_local()
        pane = restarted.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["category"] == CAT_AGENT
    finally:
        store.close()


def test_muted_window_skips_llm_but_keeps_needs(tmp_path, monkeypatch):
    config = HubConfig(tmux_muted=["devbox:lab:w"])
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_context = FakeContext()
        fake_llm = FakeLLM()
        fake_scheduler, _ = _scheduler_module()
        _patch_modules(monkeypatch, fake_context, fake_llm, fake_scheduler)
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector(local=[
            _raw("%1", content="Permission required? (y/n)")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(1500.0))
        service.sweep_local()
        service.refresh_phrases()

        assert fake_llm.phrase_calls == []
        assert fake_llm.summary_calls == []
        assert fake_context.build_calls == []
        assert service.muted_keys() == {"devbox:lab:w"}
        doc = service.document()
        window = doc["hosts"][0]["sessions"][0]["windows"][0]
        assert window["muted"] is True
        assert window["mute_key"] == "devbox:lab:w"
        assert window["needs"] == 1 and window["review"] == 0
        assert window["activity"] == "gris" and window["light"] == "gris"
        pane = window["panes"][0]
        assert pane["attention"] == "te_necesita"
        assert pane["activity"] == "quieto"
        assert pane["light"] == "rojo"
        assert doc["counts"] == {
            "rojo": 1, "ambar": 0, "verde": 0, "gris": 0,
            "te_necesita": 1, "para_revisar": 0,
            "trabajando": 0, "quietos": 1}
        assert store.load_phrases() == {}
        assert store.load_summaries() == {}
    finally:
        store.close()


def _work_then_finish(service, collector, clock, pids):
    """Sweeps that show the panes working and then finished (amber).

    Returns the moment they finished."""
    collector.local = [_raw(pid, pidx=i, content="building… esc to interrupt")
                       for i, pid in enumerate(pids)]
    service.sweep_local()
    clock.now += 135
    collector.local = [_raw(pid, pidx=i, content="done")
                       for i, pid in enumerate(pids)]
    service.sweep_local()
    clock.now += 125
    service.sweep_local()
    finished = clock.now
    clock.now += 15
    service.sweep_local()
    return finished


def test_mark_seen_turns_amber_grey_and_records_store(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector()
        clock = Clock(1000.0)
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        finished = _work_then_finish(service, collector, clock, ["%1"])
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["light"] == "ambar"
        assert pane["attention"] == "para_revisar"
        assert pane["seen"] is False and pane["finished_ago_s"] == 15

        marked = service.mark_seen(["devbox/%1"], now=1600.0)
        assert marked == 1
        assert store.load_seen()["devbox/%1"] == finished
        source = store._conn.execute(
            "SELECT source FROM tmux_seen WHERE pane_key = 'devbox/%1'"
        ).fetchone()[0]
        assert source == "web"
        window = service.document()["hosts"][0]["sessions"][0]["windows"][0]
        pane = window["panes"][0]
        assert pane["light"] == "gris"
        assert pane["attention"] == "nada"
        assert pane["seen"] is True
        assert pane["activity"] == "quieto"
        assert window["activity"] == "gris" and window["review"] == 0
        _, views = store.load_views()
        assert views[0].signals.light == "gris"
        assert service.mark_seen(["devbox/%1"], now=1700.0) == 0
    finally:
        store.close()


def test_mark_window_seen_and_muted_key_validation(tmp_path, monkeypatch):
    config = HubConfig(tmux_muted=["far:work:api"])
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector()
        clock = Clock(1000.0)
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        _work_then_finish(service, collector, clock, ["%1", "%2"])
        assert service.mark_window_seen("devbox:lab:w") == 2
        assert service.mark_window_seen("devbox:lab:other") == 0
        assert service.mark_window_seen("devbox/%1") == 0

        assert service.set_muted("devbox:lab:u", True) is True
        assert store.load_muted() == {"devbox:lab:u"}
        assert service.muted_keys() == {"far:work:api", "devbox:lab:u"}
        assert service.set_muted("devbox:lab:u", False) is True
        assert store.load_muted() == set()
        assert service.set_muted("devbox/%1", True) is False
        assert service.set_muted("", True) is False
        assert service.set_muted("devbox:lab:@1", True) is False
    finally:
        store.close()


def test_set_order_merges_absent_and_validates(tmp_path):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=FakeCollector(), llm_client=None,
                              clock=Clock(1000.0))
        assert service.set_order(
            "devbox", "lab",
            ["devbox:lab:w1", "devbox:lab:w2"]) is True
        assert store.load_orders() == {
            "devbox:lab": ["devbox:lab:w1", "devbox:lab:w2"]}
        assert service.set_order(
            "devbox", "lab",
            ["devbox:lab:w3", "devbox:lab:w1"]) is True
        saved = ["devbox:lab:w3", "devbox:lab:w1", "devbox:lab:w2"]
        assert store.load_orders()["devbox:lab"] == saved

        assert service.set_order(
            "devbox", "lab", ["devbox:other:w1"]) is False
        assert service.set_order(
            "devbox", "lab", ["devbox:lab:w1", "devbox:lab:w1"]) is False
        assert service.set_order(
            "devbox", "lab", ["devbox/%1"]) is False
        assert service.set_order("devbox", "lab", ["devbox:lab:w1", "x"]) is False
        assert service.set_order(
            "devbox", "lab",
            [f"devbox:lab:w{i}" for i in range(501)]) is False
        assert service.set_order(
            "bad:host", "lab", ["bad:host:lab:w"]) is False
        assert service.set_order("devbox", "lab", "not-a-list") is False
        assert store.load_orders()["devbox:lab"] == saved

        assert service.reset_order("devbox", "lab") is True
        assert "devbox:lab" not in store.load_orders()
        assert service.reset_order("devbox:lab", "x") is False
        assert service.reset_order("devbox", "lab") is True
    finally:
        store.close()


def test_start_and_stop_threads(tmp_path, monkeypatch):
    config = HubConfig(tmux_local_interval=0.01, tmux_remote_interval=0.01,
                       tmux_hosts=["far"], tmux_history_days=7)
    store = TmuxStore(tmp_path / "tmux.db")
    local_seen = threading.Event()
    remote_seen = threading.Event()

    class Collector:
        def collect_local(self, host, lines):
            local_seen.set()
            return HostStatus(host, True, "ok", "", scanned_at=1.0), []

        def collect_remote(self, host, lines, ssh_options):
            remote_seen.set()
            return HostStatus(host, False, "ok", "", scanned_at=2.0), []

    try:
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=Collector(), llm_client=None)
        service.start()
        assert local_seen.wait(2)
        assert remote_seen.wait(2)
        threads = list(service._threads)
        assert all(t.daemon for t in threads)
        service.stop()
        assert all(not t.is_alive() for t in threads)
        assert service._threads == []
    finally:
        store.close()


def test_dashboard_without_tmux_enabled_does_not_create_service(monkeypatch):
    import hub.config as config_module
    import hub.dashboard.server as server_module

    class FakeEventStore:
        def __init__(self):
            self.db_path = "fake.db"

        def load_recent(self, limit=500):
            return []

        def close(self):
            pass

    cfg = config_module.HubConfig(
        tmux_enabled=False, auto_attribution=False,
        filesystem_monitoring=False)
    monkeypatch.setattr(server_module, "EventStore", FakeEventStore)
    monkeypatch.setattr(config_module, "load_config", lambda: cfg)
    server = server_module.DashboardServer(providers=["pi"])
    assert server.tmux_service is None


def test_dashboard_with_tmux_enabled_creates_service(monkeypatch):
    import hub.config as config_module
    import hub.dashboard.server as server_module
    import hub.tmux.service as tmux_service_module

    class FakeEventStore:
        def __init__(self):
            self.db_path = "fake.db"

        def load_recent(self, limit=500):
            return []

        def close(self):
            pass

    created = []

    class FakeService:
        def __init__(self, config):
            self.config = config
            created.append(self)

    cfg = config_module.HubConfig(
        tmux_enabled=True, auto_attribution=False,
        filesystem_monitoring=False)
    monkeypatch.setattr(server_module, "EventStore", FakeEventStore)
    monkeypatch.setattr(config_module, "load_config", lambda: cfg)
    monkeypatch.setattr(tmux_service_module, "TmuxService", FakeService)
    server = server_module.DashboardServer(providers=["pi"])
    assert isinstance(server.tmux_service, FakeService)
    assert created == [server.tmux_service]


def test_two_sweeps_do_one_candidate_query(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    import hub.tmux.agents as agents_module

    now = 1_800_000_000.0
    folder = tmp_path / "acme"
    folder.mkdir()
    event_ts = datetime.fromtimestamp(now - 60, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    events = EventStore(db_path=tmp_path / "events.db")
    try:
        events.store({
            "provider": "opencode", "project": "acme",
            "event_type": "assistant", "timestamp": event_ts,
            "session_id": "oc-1", "summary": "hi", "cwd": str(folder),
        })
    finally:
        events.close()

    real_connect = agents_module.connect_ro
    queries = []

    class CountingConn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, params=()):
            queries.append(sql)
            return self._conn.execute(sql, params)

        def close(self):
            self._conn.close()

    def fake_connect(path, *args, **kwargs):
        return CountingConn(real_connect(path, *args, **kwargs))

    monkeypatch.setattr(agents_module, "connect_ro", fake_connect)
    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "events.db")
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    clock = Clock(now)
    collector = FakeCollector(local=[
        _raw("%1", command="opencode", path=str(folder))])
    service = TmuxService(config, store=store, local_host="devbox",
                          collector=collector, llm_client=None, clock=clock)
    try:
        service.sweep_local()
        clock.now = now + 5.0
        service.sweep_local()
        candidates = [q for q in queries
                      if "GROUP BY provider, session_id, cwd" in q]
        assert len(candidates) == 1
        assert len([q for q in queries if "event_type = 'user'" in q]) == 2
        pane = service.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["agent"]["session_id"] == "oc-1"
        assert pane["agent"]["confidence"] == "probable"

        collector.local = [
            _raw("%1", command="opencode", path=str(tmp_path / "globex"))]
        clock.now = now + 10.0
        service.sweep_local()
        candidates = [q for q in queries
                      if "GROUP BY provider, session_id, cwd" in q]
        assert len(candidates) == 2
    finally:
        store.close()


def test_event_times_cached_for_fifteen_seconds(tmp_path, monkeypatch):
    reads = []

    def fake_events(ids, db):
        reads.append(list(ids))
        return {"sess-1": 1234.0}

    monkeypatch.setattr(service_module, "last_event_times", fake_events)
    monkeypatch.setattr(service_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "events.db")
    link = AgentLink("claude", "sess-1", confidence="exacto")
    monkeypatch.setattr(service_module, "load_claude_sessions",
                        lambda d: {"%1": link})
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    clock = Clock(5000.0)
    collector = FakeCollector(local=[_raw("%1")])
    service = TmuxService(config, store=store, local_host="devbox",
                          collector=collector, llm_client=None, clock=clock)
    try:
        service.sweep_local()
        assert len(reads) == 1
        assert link.last_event_at == 1234.0
        clock.now = 5010.0
        service.sweep_local()
        assert len(reads) == 1
        clock.now = 5015.0
        service.sweep_local()
        assert len(reads) == 2
    finally:
        store.close()


def test_default_config_runs_programmatically_without_network(tmp_path,
                                                              monkeypatch):
    import json
    import socket

    from hub.config import HubConfig

    config = HubConfig()
    assert config.tmux_enabled is False
    assert config.tmux_hosts == []
    assert config.tmux_llm_servers == []
    assert config.tmux_dashboard_url == ""

    def no_network(*args, **kwargs):
        raise AssertionError("network attempted without configured servers")

    def no_llm(*args, **kwargs):
        raise AssertionError("LLM module loaded without configured servers")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(service_module, "_llm_module", no_llm)
    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        collector = FakeCollector(local=[
            _raw("%1", command="claude", path="/tmp/globex/widget-services",
                 content="API_KEY=supersecret")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, clock=Clock(5000.0))
        service.sweep_local()
        service.refresh_phrases()
        doc = service.document()
        assert service.llm_client is None
        assert doc["llm"] == {"servers": [], "queue": 0,
                              "requests_per_min": 0}
        pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["phrase"] == "" and pane["detail"] == ""
        assert "supersecret" not in json.dumps(doc)
    finally:
        store.close()


def test_phrase_feed_events_rate_limit_and_normalization(tmp_path,
                                                          monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        state = {"text": "listo 12:34"}
        fake_llm = FakeLLM(
            phrase_fn=lambda c, ctx, s: Phrase(state["text"],
                                               generated_at=5.0))
        _patch_modules(monkeypatch, FakeContext(), fake_llm,
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        clock = Clock(1000.0)
        collector = FakeCollector(local=[_raw("%1", content="screen")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        service.sweep_local()
        service.refresh_phrases()
        rows = store.load_feed()
        assert len(rows) == 1
        assert rows[0]["kind"] == "frase"
        assert rows[0]["text"] == "listo 12:34"
        assert rows[0]["pane_key"] == "devbox/%1"
        assert rows[0]["window_key"] == "devbox:lab:w"
        assert rows[0]["category"] == "agente"
        assert rows[0]["tmux_id"] == "0.0"

        clock.now = 1050.0
        state["text"] = "listo   12:35"
        service.refresh_phrases()
        assert len(store.load_feed()) == 1
        clock.now = 1060.0
        state["text"] = "nuevo"
        service.refresh_phrases()
        assert len(store.load_feed()) == 1
        clock.now = 1250.0
        state["text"] = "otro"
        service.refresh_phrases()
        rows = store.load_feed()
        assert [row["text"] for row in rows] == ["listo 12:34", "otro"]
        clock.now = 1260.0
        service.refresh_phrases()
        assert len(store.load_feed()) == 2
    finally:
        store.close()


def test_typing_feed_event_on_false_to_true_only(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        class TypingTracker:
            def __init__(self):
                self.typing = False

            def update(self, items, now, seen=None, origins=None, questions=None):
                return {
                    raw.key: SimpleNamespace(
                        activity="trabajando" if self.typing else "quieto",
                        attention="nada",
                        light="verde" if self.typing else "gris",
                        reason="", finished_at=None, last_activity_at=None,
                        seen=False, typing=self.typing)
                    for raw, _sig in items}

            def drain_auto_seen(self):
                return {}

        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        clock = Clock(1000.0)
        collector = FakeCollector(local=[_raw("%1", content="screen")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        tracker = TypingTracker()
        service._attention_tracker = tracker
        service.sweep_local()
        assert store.load_feed() == []

        tracker.typing = True
        clock.now = 1005.0
        service.sweep_local()
        rows = store.load_feed()
        assert len(rows) == 1
        assert rows[0]["kind"] == "escribiendo"
        assert rows[0]["text"] == "tú escribiendo"
        assert rows[0]["pane_key"] == "devbox/%1"
        assert rows[0]["window_key"] == "devbox:lab:w"

        clock.now = 1010.0
        service.sweep_local()
        assert len(store.load_feed()) == 1
        tracker.typing = False
        service.sweep_local()
        tracker.typing = True
        clock.now = 1020.0
        service.sweep_local()
        rows = store.load_feed()
        assert len(rows) == 2
        assert all(row["kind"] == "escribiendo"
                   and row["text"] == "tú escribiendo" for row in rows)
    finally:
        store.close()


def test_phrase_feed_masks_names_and_private_uses_metadata(tmp_path,
                                                             monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("privado\n", encoding="utf-8")
    config = HubConfig(hide_project_names=True,
                       tmux_denylist_file=str(deny))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        fake_llm = FakeLLM(phrase_fn=lambda c, ctx, s: Phrase(
            "Trabaja en ACME-BILLING y /home/u/acme-billing",
            generated_at=5.0))
        _patch_modules(monkeypatch, FakeContext(), fake_llm,
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        collector = FakeCollector(local=[
            _raw("%1", wname="acme-billing",
                 path="/home/u/acme-billing", content="pantalla uno"),
            _raw("%2", pidx=1, wname="secret",
                 path="/home/u/privado/app", content="PANTALLA-SECRETA"),
        ])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=Clock(1000.0))
        service.sweep_local()
        service.refresh_phrases()
        rows = {row["pane_key"]: row for row in store.load_feed()}
        masked = masked_label("acme-billing", True)
        work = rows["devbox/%1"]
        assert "acme-billing" not in work["text"].lower()
        assert masked in work["text"]
        assert work["window_key"] == "devbox:lab:acme-billing"
        private = rows["devbox/%2"]
        assert "PANTALLA-SECRETA" not in private["text"]
        assert "contenido oculto por privacidad" in private["text"]

        doc_raw = json_text(service.document()).lower()
        assert "acme-billing" not in doc_raw
        activity = activity_payload(service, now=1000.0)
        assert "acme-billing" not in json_text(activity).lower()
    finally:
        store.close()


def json_text(payload):
    import json
    return json.dumps(payload, ensure_ascii=False)


def test_resolve_served_keys_for_mute_order_and_seen(tmp_path, monkeypatch):
    import json

    from hub.config import masked_label
    from hub.tmux.model import served_window_key

    config = HubConfig(hide_project_names=True)
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        raw1 = _raw("%1", wname="acme-billing",
                    path="/home/u/acme-billing", content="one")
        raw1.window_id = "@1"
        raw2 = _raw("%2", widx=1, pidx=1, wname="globex",
                    path="/home/u/globex", content="two")
        raw2.window_id = "@2"
        collector = FakeCollector(local=[raw1, raw2])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=Clock(1000.0))
        service.sweep_local()
        doc = service.document()
        raw_doc = json.dumps(doc, ensure_ascii=False).lower()
        assert "acme-billing" not in raw_doc and "globex" not in raw_doc
        served1 = served_window_key("devbox", "lab", "acme-billing", True)
        served2 = served_window_key("devbox", "lab", "globex", True)
        windows = {w["name"]: w for w in
                   doc["hosts"][0]["sessions"][0]["windows"]}
        assert set(windows) == {masked_label("acme-billing", True),
                                masked_label("globex", True)}
        assert {w["mute_key"] for w in windows.values()} == {served1, served2}
        assert service.resolve_window_key(served1) == "devbox:lab:acme-billing"

        assert service.set_muted(served1, True) is True
        assert store.load_muted() == {"devbox:lab:acme-billing"}
        doc = service.document()
        acme_window = next(
            w for w in doc["hosts"][0]["sessions"][0]["windows"]
            if w["mute_key"] == served1)
        assert acme_window["muted"] is True

        assert service.set_order("devbox", "lab", [served2, served1]) is True
        assert store.load_orders()["devbox:lab"] == [
            "devbox:lab:globex", "devbox:lab:acme-billing"]
        doc = service.document()
        session = doc["hosts"][0]["sessions"][0]
        assert session["custom_order"] is True
        assert [w["mute_key"] for w in session["windows"]] == [served2, served1]

        service._attention["devbox/%1"] = SimpleNamespace(
            finished_at=123.0, seen=False)
        assert service.mark_window_seen(served1) == 1
        assert store.load_seen()["devbox/%1"] == 123.0
        assert service.set_order(
            "devbox", "lab", ["devbox:lab:#deadbeef00"]) is False
    finally:
        store.close()


class _FakeAttentionTracker:
    def __init__(self):
        self.default = {
            "activity": "quieto", "attention": "nada", "light": "gris",
            "reason": "", "finished_at": None, "last_activity_at": None,
            "seen": False, "typing": False, "last_typing_at": None,
            "input_sent_at": None,
        }
        self.by_key = {}

    def set(self, key, **values):
        self.by_key.setdefault(key, {}).update(values)

    def update(self, items, now, seen=None, origins=None, questions=None):
        out = {}
        for raw, _sig in items:
            props = dict(self.default)
            props.update(self.by_key.get(raw.key, {}))
            out[raw.key] = SimpleNamespace(**props)
        return out

    def drain_auto_seen(self):
        return {}


def _iso_ts(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def test_indication_from_events_db_filters_system_tool_and_private(
        tmp_path, monkeypatch):
    now = 1_800_000_000.0
    events_db = tmp_path / "events.db"
    events = EventStore(db_path=events_db)
    try:
        for sid in ("sess-1", "sess-2"):
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "assistant",
                "timestamp": _iso_ts(now - 100.0), "session_id": sid,
                "summary": "baseline",
            })
    finally:
        events.close()
    deny = tmp_path / "deny.txt"
    deny.write_text("privado\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny))
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(
            service_module, "load_claude_sessions",
            lambda d: {"%1": AgentLink("claude", "sess-1", "", ""),
                       "%2": AgentLink("claude", "sess-2", "", "")})
        monkeypatch.setattr(service_module, "map_other_agents",
                            lambda *args, **kwargs: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: events_db)
        clock = Clock(now)
        collector = FakeCollector(local=[
            _raw("%1", wname="w", path="/tmp/acme", content="pantalla"),
            _raw("%2", pidx=1, wname="w", path="/home/u/privado/app",
                 content="pantalla"),
        ])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=clock)
        service._attention_tracker = _FakeAttentionTracker()
        service.sweep_local()

        events = EventStore(db_path=events_db)
        try:
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 20.0),
                "session_id": "sess-1", "summary": "primer mensaje humano",
                "full_text": "primer mensaje humano",
            })
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 19.0),
                "session_id": "sess-1",
                "summary": "<system-reminder> recordatorio",
                "full_text": "<system-reminder> recordatorio",
            })
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 18.0),
                "session_id": "sess-1", "summary": "tool output",
                "full_text": "tool output", "tool_name": "Bash",
            })
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 17.0),
                "session_id": "sess-1", "summary": "", "full_text": "",
            })
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 16.0),
                "session_id": "sess-2", "summary": "contenido secreto",
                "full_text": "contenido secreto",
            })
        finally:
            events.close()
        clock.now = now + 5.0
        service.sweep_local()
        rows = store.load_feed()
        indications = [r for r in rows if r["kind"] == "indicacion"]
        assert len(indications) == 2
        by_key = {r["pane_key"]: r for r in indications}
        first = by_key["devbox/%1"]
        assert first["text"] == (
            "📨 recibió indicación (automática): primer mensaje humano")
        assert first["ts"] == now - 20.0
        assert first["window_key"] == "devbox:lab:w"
        assert first["category"] == "agente"
        assert first["tmux_id"] == "0.0"
        private = by_key["devbox/%2"]
        assert private["text"] == "📨 recibió indicación (automática)"
        assert "contenido secreto" not in private["text"]

        clock.now = now + 10.0
        service.sweep_local()
        assert len([r for r in store.load_feed()
                    if r["kind"] == "indicacion"]) == 2
    finally:
        store.close()


def test_indication_origin_tuya_and_collapse_two_messages(tmp_path,
                                                           monkeypatch):
    from datetime import datetime, timezone
    now = 1_800_000_000.0
    events_db = tmp_path / "events.db"
    events = EventStore(db_path=events_db)
    try:
        events.store({
            "provider": "claude", "project": "widget-services",
            "event_type": "assistant", "timestamp": _iso_ts(now - 100.0),
            "session_id": "sess-1", "summary": "baseline",
        })
    finally:
        events.close()
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(
            service_module, "load_claude_sessions",
            lambda d: {"%1": AgentLink("claude", "sess-1", "", "")})
        monkeypatch.setattr(service_module, "map_other_agents",
                            lambda *args, **kwargs: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: events_db)
        clock = Clock(now)
        collector = FakeCollector(local=[_raw("%1", content="pantalla")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=clock)
        tracker = _FakeAttentionTracker()
        service._attention_tracker = tracker
        service.sweep_local()
        tracker.set("devbox/%1", last_typing_at=now - 15.0)
        events = EventStore(db_path=events_db)
        try:
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 5.0),
                "session_id": "sess-1", "summary": "primero",
                "full_text": "primero",
            })
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 2.0),
                "session_id": "sess-1", "summary": "segundo",
                "full_text": "segundo",
            })
        finally:
            events.close()
        clock.now = now + 5.0
        service.sweep_local()
        rows = [r for r in store.load_feed() if r["kind"] == "indicacion"]
        assert len(rows) == 1
        assert rows[0]["text"] == "📨 recibió indicación (tuya): segundo"
        assert rows[0]["ts"] == now - 2.0
    finally:
        store.close()


def test_indication_hide_project_names_masks_message(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    events_db = tmp_path / "events.db"
    events = EventStore(db_path=events_db)
    try:
        events.store({
            "provider": "claude", "project": "widget-services",
            "event_type": "assistant", "timestamp": _iso_ts(now - 100.0),
            "session_id": "sess-1", "summary": "baseline",
        })
    finally:
        events.close()
    config = HubConfig(hide_project_names=True)
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(
            service_module, "load_claude_sessions",
            lambda d: {"%1": AgentLink("claude", "sess-1", "", "")})
        monkeypatch.setattr(service_module, "map_other_agents",
                            lambda *args, **kwargs: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: events_db)
        clock = Clock(now)
        collector = FakeCollector(local=[
            _raw("%1", wname="acme-billing",
                 path="/home/u/acme-billing", content="pantalla")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=clock)
        service._attention_tracker = _FakeAttentionTracker()
        service.sweep_local()
        events = EventStore(db_path=events_db)
        try:
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 5.0),
                "session_id": "sess-1",
                "summary": "Trabaja en ACME-BILLING por favor",
                "full_text": "Trabaja en ACME-BILLING por favor",
            })
        finally:
            events.close()
        clock.now = now + 5.0
        service.sweep_local()
        rows = [r for r in store.load_feed() if r["kind"] == "indicacion"]
        assert len(rows) == 1
        assert "acme-billing" not in rows[0]["text"].lower()
        assert masked_label("acme-billing", True) in rows[0]["text"]
    finally:
        store.close()


def test_indication_fallback_input_sent_then_working_and_expiry(
        tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: tmp_path / "absent.db")
        clock = Clock(1000.0)
        collector = FakeCollector(local=[_raw("%1", content="pantalla")])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=clock)
        tracker = _FakeAttentionTracker()
        service._attention_tracker = tracker
        service.sweep_local()
        assert store.load_feed() == []

        clock.now = 1005.0
        tracker.set("devbox/%1", input_sent_at=1005.0,
                    last_typing_at=1000.0, activity="quieto")
        service.sweep_local()
        assert store.load_feed() == []
        clock.now = 1010.0
        tracker.set("devbox/%1", activity="trabajando")
        service.sweep_local()
        rows = [r for r in store.load_feed() if r["kind"] == "indicacion"]
        assert len(rows) == 1
        assert rows[0]["text"] == "📨 recibió indicación (tuya)"
        assert rows[0]["ts"] == 1005.0

        # A new send that never becomes working expires after two sweeps.
        tracker.set("devbox/%1", activity="quieto", input_sent_at=1020.0,
                    last_typing_at=None)
        clock.now = 1020.0
        service.sweep_local()
        clock.now = 1025.0
        service.sweep_local()
        clock.now = 1030.0
        service.sweep_local()
        clock.now = 1035.0
        tracker.set("devbox/%1", activity="trabajando")
        service.sweep_local()
        assert len([r for r in store.load_feed()
                    if r["kind"] == "indicacion"]) == 1
    finally:
        store.close()


def test_indication_fallback_suppressed_by_db_message_and_muted(
        tmp_path, monkeypatch):
    now = 1_800_000_000.0
    events_db = tmp_path / "events.db"
    events = EventStore(db_path=events_db)
    try:
        events.store({
            "provider": "claude", "project": "widget-services",
            "event_type": "assistant", "timestamp": _iso_ts(now - 100.0),
            "session_id": "sess-1", "summary": "baseline",
        })
    finally:
        events.close()
    config = HubConfig(tmux_muted=["devbox:lab:muted"])
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(
            service_module, "load_claude_sessions",
            lambda d: {"%1": AgentLink("claude", "sess-1", "", "")})
        monkeypatch.setattr(service_module, "map_other_agents",
                            lambda *args, **kwargs: {})
        monkeypatch.setattr(service_module, "_events_db_path",
                            lambda: events_db)
        clock = Clock(now)
        collector = FakeCollector(local=[
            _raw("%1", content="pantalla"),
            _raw("%2", pidx=1, wname="muted", content="pantalla"),
        ])
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=None,
                              clock=clock)
        tracker = _FakeAttentionTracker()
        service._attention_tracker = tracker
        service.sweep_local()
        events = EventStore(db_path=events_db)
        try:
            events.store({
                "provider": "claude", "project": "widget-services",
                "event_type": "user", "timestamp": _iso_ts(now - 5.0),
                "session_id": "sess-1", "summary": "mensaje real",
                "full_text": "mensaje real",
            })
        finally:
            events.close()
        clock.now = now + 1.0
        tracker.set("devbox/%1", input_sent_at=now - 5.0, activity="quieto")
        tracker.set("devbox/%2", input_sent_at=now - 5.0, activity="trabajando")
        service.sweep_local()
        clock.now = now + 6.0
        tracker.set("devbox/%1", activity="trabajando")
        service.sweep_local()
        rows = [r for r in store.load_feed() if r["kind"] == "indicacion"]
        assert len(rows) == 1
        assert rows[0]["pane_key"] == "devbox/%1"
        assert rows[0]["text"] == "📨 recibió indicación (automática): mensaje real"
    finally:
        store.close()


def test_user_messages_query_once_per_sweep_for_mapped_sessions(
        tmp_path, monkeypatch):
    now = 1_800_000_000.0
    calls = []

    def fake_user_messages(session_ids, db_path, since):
        calls.append((sorted(session_ids), since))
        return []

    monkeypatch.setattr(service_module, "user_messages_since",
                        fake_user_messages)
    monkeypatch.setattr(
        service_module, "load_claude_sessions",
        lambda d: {"%1": AgentLink("claude", "sess-1", "", ""),
                   "%2": AgentLink("claude", "sess-1", "", "")})
    monkeypatch.setattr(service_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=FakeCollector(local=[
                                  _raw("%1"), _raw("%2", pidx=1)]),
                              llm_client=None, clock=Clock(now))
        service._attention_tracker = _FakeAttentionTracker()
        service.sweep_local()
        assert len(calls) == 1
        assert calls[0][0] == ["sess-1"]
        clock = service._clock
        service._clock = Clock(now + 5.0)
        service.sweep_local()
        assert len(calls) == 2
    finally:
        store.close()


def test_pending_review_survives_a_service_restart(tmp_path, monkeypatch):
    config = HubConfig()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                       _scheduler_module()[0])
        monkeypatch.setattr(service_module, "load_claude_sessions",
                            lambda d: {})
        collector = FakeCollector()
        clock = Clock(1000.0)
        service = TmuxService(config, store=store, local_host="devbox",
                              collector=collector, llm_client=FakeClient(),
                              clock=clock)
        finished = _work_then_finish(service, collector, clock, ["%1"])
        assert store.load_reviews() == {"devbox/%1": finished}

        clock.now += 60
        again = TmuxService(config, store=store, local_host="devbox",
                            collector=collector, llm_client=FakeClient(),
                            clock=clock)
        again.sweep_local()
        pane = again.document()["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
        assert pane["attention"] == "para_revisar" and pane["light"] == "ambar"
        assert again.mark_seen(["devbox/%1"]) == 1
        assert store.load_reviews() == {}
    finally:
        store.close()


def test_startup_warns_only_for_cloud_llm_servers(tmp_path, monkeypatch,
                                                  caplog):
    import logging

    config = HubConfig(tmux_llm_servers=[
        {"name": "local-ollama", "url": "http://localhost:11434/v1",
         "model": "m"},
        {"name": "local-flag", "url": "https://api.openai.com/v1",
         "model": "m", "local": True},
        {"name": "cloud-api", "url": "https://openrouter.ai/api/v1",
         "model": "m"},
    ])
    store = TmuxStore(tmp_path / "tmux.db")
    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    service = TmuxService(config, store=store, local_host="devbox",
                          collector=FakeCollector(), llm_client=None)
    monkeypatch.setattr(service, "_start_thread", lambda *a, **k: None)
    try:
        with caplog.at_level(logging.WARNING, logger="hub.tmux.service"):
            service.start()
        warnings = [r.getMessage() for r in caplog.records
                    if "no es local" in r.getMessage()]
        assert warnings == [
            "[tmux] el servidor LLM cloud-api no es local: se le manda "
            "contenido redactado de los panes fuera de esta máquina "
            "(opt-in)"]
        doc = service.document()
        by_name = {s["name"]: s for s in doc["llm"]["servers"]}
        assert by_name["local-ollama"]["cloud"] is False
        assert by_name["local-flag"]["cloud"] is False
        assert by_name["cloud-api"]["cloud"] is True
    finally:
        service.stop()
        store.close()


def test_view_privacy_modes_choose_the_hidden_terms(tmp_path):
    from hub.tmux.service import view_privacy_terms
    shared = tmp_path / "shared.txt"
    shared.write_text("acme\n", encoding="utf-8")
    own = tmp_path / "own.txt"
    own.write_text("globex\n", encoding="utf-8")
    base = dict(tmux_denylist_file=str(shared), tmux_privacy_file=str(own))
    assert view_privacy_terms(HubConfig(**base)) == (["acme"], ["acme"])
    assert view_privacy_terms(HubConfig(tmux_privacy="off", **base)) == ([], ["acme"])
    view, glob = view_privacy_terms(HubConfig(
        tmux_privacy="own", tmux_privacy_terms=["initech"], **base))
    assert view == ["initech", "globex"] and glob == ["acme"]


def test_privacy_mode_decides_whether_session_text_reaches_llm(
        tmp_path, monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    for mode, expect_private, expect_calls in (("off", False, 1),
                                                ("shared", True, 0)):
        config = HubConfig(tmux_denylist_file=str(deny), tmux_privacy=mode)
        store = TmuxStore(tmp_path / f"tmux-{mode}.db")
        try:
            _patch_modules(monkeypatch, FakeContext(), FakeLLM(),
                           _scheduler_module()[0])
            monkeypatch.setattr(service_module, "load_claude_sessions",
                                lambda d: {})
            calls = []
            monkeypatch.setattr(
                service_module, "last_messages",
                lambda *a, **k: calls.append(a) or "SESSION-TEXT")
            collector = FakeCollector(local=[
                _raw("%1", path="/home/u/acme/app", content="screen")])
            service = TmuxService(config, store=store, local_host="devbox",
                                  collector=collector,
                                  llm_client=RecordingClient(),
                                  clock=Clock(9000.0))
            service.sweep_local()
            sig = service._signals["devbox/%1"]
            assert sig.private is expect_private
            sig.agent = AgentLink(provider="claude", session_id="s1",
                                  status="", confidence="exacta",
                                  last_event_at=8990.0)
            service.refresh_phrases()
            assert len(calls) == expect_calls
        finally:
            store.close()
