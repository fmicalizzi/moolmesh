"""Window summary v2: JSON prompt, fallback, debounce, metadata and highlights."""
import json
import threading
import time
from types import SimpleNamespace

import hub.tmux.service as service_module
from hub.config import HubConfig, masked_label
from hub.tmux.model import (LIGHT_GREY, LIGHT_RED, HostStatus, PaneRaw,
                            PaneView, Phrase, Signals, api_document)
from hub.tmux.service import TmuxService
from hub.tmux.store import TmuxStore
from hub.tmux.summary import SUMMARY_MAX_BULLETS, fallback_summary


class Clock:
    def __init__(self, now=1000.0):
        self.now = float(now)

    def __call__(self):
        return self.now


class FakeContext:
    def build(self, content, agent_text="", max_chars=6000,
              agent_max_chars=3000):
        return f"CTX|{content}|{agent_text}"

    def tail_lines(self, content, n=40):
        return [line for line in content.splitlines() if line][-n:]


class ReplyClient:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, system, user, max_tokens=200):
        self.calls.append((system, user))
        return self.reply, "srv"

    def status(self):
        return {"servers": [{"name": "srv", "ok": True, "inflight": 0,
                             "last_error": ""}], "requests_per_min": 0.0}


class FakeLLM:
    """Module-like fake with real summary_for_window validation when wrapped."""

    LLMUnavailable = RuntimeError

    def __init__(self, clock, phrase_fn=None, summary_fn=None):
        self.clock = clock
        self.phrase_calls = []
        self.summary_calls = []
        self.fallback_calls = []
        self.phrase_fn = phrase_fn
        self.summary_fn = summary_fn

    def phrase_for_pane(self, client, context_text, signals_summary,
                        category="otro", kind=None, conversation=None):
        self.phrase_calls.append((client, context_text, signals_summary,
                                  category))
        if self.phrase_fn is not None:
            return self.phrase_fn(self.clock, context_text, signals_summary)
        text = context_text.split("CTX|", 1)[-1].split("|", 1)[0]
        return Phrase(f"frase {text}", generated_at=self.clock.now,
                      detail=f"detalle {text}")

    def summary_for_window(self, client, window_name, pane_phrases,
                           conversation=None):
        self.summary_calls.append((client, window_name, list(pane_phrases)))
        if self.summary_fn is not None:
            return self.summary_fn(self.clock, client, window_name,
                                   pane_phrases)
        return Phrase("resumen", generated_at=self.clock.now,
                      bullets=["viñeta"], full_text="texto completo",
                      bullet_panes=[0])

    def fallback_summary(self, pane_states):
        self.fallback_calls.append(list(pane_states))
        return fallback_summary(pane_states)


class SyncScheduler:
    def __init__(self, client, max_per_server=2, jitter=2.0):
        pass

    def plan(self, items):
        return [item[0] for item in items]

    def run(self, jobs):
        return {key: fn() for key, fn in jobs}


class FakeCollector:
    def __init__(self, panes):
        self.panes = list(panes)

    def collect_local(self, host, lines):
        return HostStatus(host, True, "ok", "", scanned_at=1000.0), list(
            self.panes)

    def collect_remote(self, host, lines, ssh_options=None):
        return HostStatus(host, False, "sin conexión", "timeout"), []


def _raw(pid, pidx=None, widx=0, wname="work", wid="@1", command="claude",
         path="/tmp/acme/project", content="pantalla", role_label=""):
    return PaneRaw(
        host="devbox", session="lab", window_index=widx, window_name=wname,
        window_id=wid, pane_id=pid,
        pane_index=int(pid[1:]) if pidx is None else pidx, pid=100,
        command=command, path=path, title="", active=True, dead=False,
        window_activity=1000, width=80, height=24, content=content,
        role_label=role_label)


def _setup(monkeypatch, tmp_path, clock, fake_llm, panes, config=None,
           client=None):
    monkeypatch.setattr(service_module, "load_claude_sessions",
                        lambda d: {})
    monkeypatch.setattr(service_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    monkeypatch.setattr(service_module, "context", FakeContext())
    monkeypatch.setattr(service_module, "scheduler",
                        SimpleNamespace(Scheduler=SyncScheduler))
    monkeypatch.setattr(service_module, "llm", fake_llm)
    cfg = config or HubConfig(tmux_denylist_file="")
    store = TmuxStore(tmp_path / "tmux.db")
    service = TmuxService(cfg, store=store, local_host="devbox",
                          collector=FakeCollector(panes),
                          llm_client=client, clock=clock)
    return service, store


def _window(service, index=0):
    window = service.document()["hosts"][0]["sessions"][0]["windows"][index]
    return window


def _valid_summary_reply(bullets, resumen="resumen corto",
                         completo="texto completo"):
    return json.dumps({
        "resumen": resumen,
        "vinetas": [{"pane": pane, "texto": text}
                    for pane, text in bullets],
        "completo": completo,
    })


def test_valid_json_bullets_role_label_metadata_and_word_cut(
        tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = [_raw(f"%{i + 1}", pidx=i, role_label=f"ROL-{i}",
                  content=f"screen {i}") for i in range(5)]
    long_summary = "uno dos tres cuatro cinco seis " * 10
    reply = _valid_summary_reply(
        [(i, f"viñeta {i}") for i in range(5)],
        resumen=long_summary,
        completo="texto completo de la ventana con detalle")
    from hub.tmux.llm import summary_for_window as real_summary

    def summary_fn(monkeypatch_clock, client, window_name, texts):
        return real_summary(client, window_name, texts,
                            now=monkeypatch_clock.now)
    fake_client = ReplyClient(reply)
    fake_llm = FakeLLM(clock, summary_fn=summary_fn)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=fake_client)
    try:
        service.sweep_local()
        service.refresh_phrases()
        window = _window(service)
        assert len(fake_llm.summary_calls) == 1
        summary_prompt = "\n".join(
            user for system, user in fake_client.calls
            if "ventana" in user.lower())
        assert "ROL-" not in json.dumps(
            [call[2] for call in fake_llm.summary_calls], ensure_ascii=False)
        assert "ROL-" not in summary_prompt
        assert window["summary_bullets"] == [
            f"ROL-{i}: viñeta {i}" for i in range(4)]
        assert len(window["summary_bullets"]) == SUMMARY_MAX_BULLETS
        assert window["summary_error"] is None
        assert window["summary_revision"] == 1
        assert window["summary_updated_at"] == 1000.0
        assert window["summary_age_s"] == 0
        assert window["summary_pending"] is False
        assert window["summary_pane_ids"] == [
            f"devbox/%{i + 1}" for i in range(5)]
        assert window["summary_full"] == (
            "texto completo de la ventana con detalle")
        assert len(window["summary"]) <= 120
        assert not window["summary"].endswith(" ")
        assert long_summary.strip().startswith(window["summary"])
        assert long_summary.strip()[len(window["summary"])] == " "
        assert window["highlights"][0]["light"] == LIGHT_GREY
        assert window["highlights"][0]["role_label"] == "ROL-0"
        assert window["highlights"][0]["phrase"] == "frase screen 0"
    finally:
        store.close()


def test_invalid_json_and_llm_failure_fall_back_deterministically(
        tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = [_raw(f"%{i + 1}", pidx=i, role_label=f"R{i}",
                  content=f"screen {i}") for i in range(5)]
    fake_client = ReplyClient("esto no es JSON")
    from hub.tmux.llm import summary_for_window as real_summary

    def bad_summary(_clock, client, window_name, texts):
        return real_summary(client, window_name, texts,
                            now=_clock.now)
    fake_llm = FakeLLM(clock, summary_fn=bad_summary)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=fake_client)
    try:
        service.sweep_local()
        service.refresh_phrases()
        window = _window(service)
        assert window["summary_error"] == "respuesta inválida del LLM"
        assert window["summary"].startswith("5 panes:")
        assert len(window["summary_bullets"]) == 4
        assert window["summary_bullets"][0] == "R0: frase screen 0"
        assert window["summary_full"]
        assert window["summary_revision"] == 1
        # The LLM failed: the window stays pending (one retry is scheduled).
        assert window["summary_pending"] is True
        assert window["summary_pane_ids"] == [
            f"devbox/%{i + 1}" for i in range(5)]
    finally:
        store.close()

    clock2 = Clock(1000.0)
    panes2 = [_raw("%1", content="screen 0")]
    tmp2 = tmp_path / "two"
    tmp2.mkdir()

    def boom(_clock, client, window_name, texts):
        raise RuntimeError("llm caído")
    fake_llm2 = FakeLLM(clock2, summary_fn=boom)
    service2, store2 = _setup(monkeypatch, tmp2, clock2, fake_llm2,
                              panes2, client=ReplyClient("no usado"))
    try:
        service2.sweep_local()
        service2.refresh_phrases()
        window2 = _window(service2)
        assert window2["summary_error"] == "llm caído"
        assert window2["summary"].startswith("1 pane:")
        assert window2["summary_bullets"]
        assert window2["summary_full"]
        assert window2["summary_revision"] == 1
    finally:
        store2.close()


def test_pending_revision_and_debounce_with_fake_clock(tmp_path, monkeypatch):
    clock = Clock(1000.0)
    state = {"text": "uno"}
    panes = [_raw("%1", role_label="ROL", content="screen")]

    def phrase_fn(now_clock, ctx, summary):
        return Phrase(state["text"], generated_at=now_clock.now,
                      detail=f"detalle {state['text']}")

    def summary_fn(now_clock, client, window_name, texts):
        return Phrase(f"resumen {state['text']}",
                      generated_at=now_clock.now,
                      bullets=[f"b {state['text']}"],
                      full_text=f"full {state['text']}",
                      bullet_panes=[0])

    fake_llm = FakeLLM(clock, phrase_fn=phrase_fn, summary_fn=summary_fn)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        first = _window(service)
        assert first["summary_pending"] is False
        assert first["summary_revision"] == 1
        assert first["summary_updated_at"] == 1000.0
        assert len(fake_llm.summary_calls) == 1

        for moment, text in ((1005.0, "dos"), (1010.0, "tres"),
                             (1014.0, "cuatro")):
            clock.now = moment
            state["text"] = text
            service.refresh_phrases()
            assert len(fake_llm.summary_calls) == 1
            window = _window(service)
            assert window["summary_pending"] is True
            assert window["summary_revision"] == 1

        clock.now = 1015.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        window = _window(service)
        assert window["summary"] == "resumen cuatro"
        assert window["summary_bullets"] == ["ROL: b cuatro"]
        assert window["summary_revision"] == 2
        assert window["summary_updated_at"] == 1015.0
        assert window["summary_pending"] is False

        clock.now = 1020.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
    finally:
        store.close()


class LightTracker:
    def __init__(self, clock):
        self.clock = clock
        self.light = LIGHT_GREY
        self.changed_at = 1000.0

    def update(self, items, now, seen=None, origins=None, questions=None):
        return {
            raw.key: SimpleNamespace(
                activity="quieto", attention="nada", light=self.light,
                reason="", finished_at=None, last_activity_at=None,
                seen=False, typing=False, light_changed_at=self.changed_at)
            for raw, _sig in items}

    def pending_reviews(self):
        return {}

    def drain_auto_seen(self):
        return {}


def test_light_change_triggers_summary_after_debounce(tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = [_raw("%1", content="screen")]
    fake_llm = FakeLLM(clock)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=SimpleNamespace())
    tracker = LightTracker(clock)
    service._attention_tracker = tracker
    try:
        service.sweep_local()
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 1
        assert _window(service)["summary_pending"] is False

        clock.now = 1005.0
        tracker.light = LIGHT_RED
        tracker.changed_at = 1005.0
        service.sweep_local()
        assert _window(service)["summary_pending"] is True
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 1

        clock.now = 1015.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        window = _window(service)
        assert window["summary_revision"] == 2
        assert window["summary_pending"] is False
    finally:
        store.close()


def test_global_per_minute_cap_is_respected(tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = []
    for index in range(4):
        panes.append(_raw(f"%{index + 1}", widx=index, wid=f"@{index + 1}",
                          wname=f"w{index}", content=f"screen {index}"))
    fake_llm = FakeLLM(clock)
    config = HubConfig(tmux_denylist_file="",
                       tmux_summary_max_per_minute=2)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            config=config, client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        clock.now = 1010.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        clock.now = 1061.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 4
    finally:
        store.close()


def test_global_concurrent_cap_is_respected(tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = []
    for index in range(3):
        panes.append(_raw(f"%{index + 1}", widx=index, wid=f"@{index + 1}",
                          wname=f"w{index}", content=f"screen {index}"))
    lock = threading.Lock()
    state = {"inflight": 0, "peak": 0}

    def slow_summary(now_clock, client, window_name, texts):
        with lock:
            state["inflight"] += 1
            state["peak"] = max(state["peak"], state["inflight"])
        time.sleep(0.03)
        with lock:
            state["inflight"] -= 1
        return Phrase("resumen", generated_at=now_clock.now,
                      bullets=["b"], full_text="full", bullet_panes=[0])

    fake_llm = FakeLLM(clock, summary_fn=slow_summary)
    config = HubConfig(tmux_denylist_file="",
                       tmux_summary_max_concurrent=1)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            config=config, client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        # Only the free capacity is launched per pass; the rest wait dirty.
        assert len(fake_llm.summary_calls) == 1
        pending = [w["summary_pending"] for w in
                   service.document()["hosts"][0]["sessions"][0]["windows"]]
        assert pending == [False, True, True]
        service.refresh_phrases()
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 3
        assert state["peak"] == 1
    finally:
        store.close()


def test_privacy_mask_and_redaction_in_bullets_full_and_highlights(
        tmp_path, monkeypatch):
    clock = Clock(1000.0)
    token = "ghp_" + "a" * 24
    panes = [_raw("%1", wname="acme", path="/tmp/acme",
                  content="acme screen", role_label="ROL acme")]

    def summary_fn(now_clock, client, window_name, texts):
        return Phrase(f"resumen acme {token}", generated_at=now_clock.now,
                      bullets=[f"viñeta acme {token}"],
                      full_text=f"completo acme {token}",
                      bullet_panes=[0])

    fake_llm = FakeLLM(clock, summary_fn=summary_fn)
    config = HubConfig(hide_project_names=True, tmux_denylist_file="")
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            config=config, client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        window = _window(service)
        blob = json.dumps(window, ensure_ascii=False)
        alias = masked_label("acme", True)
        assert "acme" not in blob.lower()
        assert token not in blob
        assert "[REDACTADO]" in blob
        assert alias in blob
        assert window["summary_bullets"][0].startswith("ROL")
        assert window["summary_bullets"][0].endswith("[REDACTADO]")
        assert window["summary_bullets"][0].count(alias) >= 2
        assert alias in window["summary_full"]
        assert token not in window["summary_full"]
        assert window["highlights"][0]["role_label"].startswith("ROL")
        assert alias in window["highlights"][0]["role_label"]
        assert alias in window["highlights"][0]["phrase"]
        sent = json.dumps(
            [(call[1], call[2]) for call in fake_llm.summary_calls],
            ensure_ascii=False)
        assert "acme" not in sent.lower() and token not in sent
        assert "ROL acme" not in sent
    finally:
        store.close()


def test_no_llm_client_uses_deterministic_fallback_only(tmp_path, monkeypatch):
    clock = Clock(1000.0)
    panes = [_raw(f"%{i + 1}", pidx=i, role_label=f"R{i}",
                  content=f"screen {i}") for i in range(5)]

    def no_llm_module():
        raise AssertionError("LLM module loaded without a configured client")

    monkeypatch.setattr(service_module, "load_claude_sessions", lambda d: {})
    monkeypatch.setattr(service_module, "map_other_agents",
                        lambda *args, **kwargs: {})
    monkeypatch.setattr(service_module, "_events_db_path",
                        lambda: tmp_path / "absent.db")
    monkeypatch.setattr(service_module, "context", FakeContext())
    monkeypatch.setattr(service_module, "scheduler",
                        SimpleNamespace(Scheduler=SyncScheduler))
    monkeypatch.setattr(service_module, "_llm_module", no_llm_module)
    store = TmuxStore(tmp_path / "tmux.db")
    service = TmuxService(HubConfig(tmux_denylist_file=""), store=store,
                          local_host="devbox", collector=FakeCollector(panes),
                          llm_client=None, clock=clock)
    try:
        service.sweep_local()
        service.refresh_phrases()
        window = _window(service)
        assert window["summary"].startswith("5 panes:")
        assert window["summary_error"] is None
        assert len(window["summary_bullets"]) == 4
        assert window["summary_bullets"][0].startswith("R0: ")
        assert window["summary_full"]
        assert window["summary_revision"] == 1
        assert window["summary_pending"] is False
        assert window["summary_pane_ids"] == [
            f"devbox/%{i + 1}" for i in range(5)]
    finally:
        store.close()


def test_highlights_are_deterministic_and_summary_pending_simple():
    def att(light, changed_at):
        return SimpleNamespace(
            activity="quieto", attention="nada", light=light, reason="",
            finished_at=None, last_activity_at=None, seen=False,
            light_changed_at=changed_at)

    raw1 = _raw("%1", pidx=0)
    raw2 = _raw("%2", pidx=1)
    raw2.role_label = "ROL"
    views = [
        PaneView(raw1, Signals("QUIETO", LIGHT_GREY),
                 Phrase("verde frase", generated_at=95.0),
                 attention=att(LIGHT_GREY, 90.0)),
        PaneView(raw2, Signals("ESPERA", LIGHT_RED),
                 Phrase("roja frase", generated_at=98.0),
                 attention=att(LIGHT_RED, 98.0)),
    ]
    first = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0)
    second = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0)
    w1 = first["hosts"][0]["sessions"][0]["windows"][0]
    w2 = second["hosts"][0]["sessions"][0]["windows"][0]
    assert w1["highlights"] == w2["highlights"]
    assert [item["key"] for item in w1["highlights"]] == [
        "devbox/%2", "devbox/%1"]
    assert w1["highlights"][0]["light"] == LIGHT_RED
    assert w1["highlights"][0]["role_label"] == "ROL"
    assert w1["highlights"][0]["phrase"] == "roja frase"
    assert w1["highlights"][0]["phrase_age_s"] == 2
    assert w1["highlights"][1]["light"] == LIGHT_GREY
    assert w1["highlights"][1]["phrase_age_s"] == 5
    assert w1["summary_pending"] is True
    assert w1["summary_revision"] == 0
    assert w1["summary_updated_at"] is None
    assert w1["summary_error"] is None

    summaries = {"devbox/lab/@1": Phrase(
        "resumen", generated_at=100.0, bullets=["b"], full_text="full",
        pane_ids=["devbox/%1", "devbox/%2"], revision=1)}
    fresh = api_document([HostStatus("devbox", True)], views, summaries,
                         {}, 100.0)
    wf = fresh["hosts"][0]["sessions"][0]["windows"][0]
    assert wf["summary_pending"] is False
    assert wf["summary_revision"] == 1
    assert wf["summary_updated_at"] == 100.0
    assert wf["summary_bullets"] == ["b"]
    assert wf["summary_full"] == "full"

    views[0].phrase = Phrase("nueva", generated_at=101.0)
    stale = api_document([HostStatus("devbox", True)], views, summaries,
                         {}, 102.0)
    ws = stale["hosts"][0]["sessions"][0]["windows"][0]
    assert ws["summary_pending"] is True


def test_summary_persistence_round_trip_and_config_defaults(tmp_path,
                                                           monkeypatch):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        store.save_summary("devbox/lab/@1", Phrase(
            "resumen", generated_at=10.0, server="srv",
            error="", bullets=["b1", "b2"], full_text="texto completo",
            pane_ids=["devbox/%1"], revision=3))
    finally:
        store.close()
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        loaded = store.load_summaries()["devbox/lab/@1"]
        assert loaded.bullets == ["b1", "b2"]
        assert loaded.full_text == "texto completo"
        assert loaded.pane_ids == ["devbox/%1"]
        assert loaded.revision == 3
    finally:
        store.close()

    import hub.config as config_module
    config_path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    defaults = HubConfig()
    assert defaults.tmux_summary_debounce_s == 15.0
    assert defaults.tmux_summary_max_concurrent == 2
    assert defaults.tmux_summary_max_per_minute == 12
    config_path.write_text(
        "[tmux]\nsummary_debounce_s = 20\nsummary_max_concurrent = 1\n"
        "summary_max_per_minute = 5\n", encoding="utf-8")
    loaded_cfg = config_module.load_config()
    assert loaded_cfg.tmux_summary_debounce_s == 20.0
    assert loaded_cfg.tmux_summary_max_concurrent == 1
    assert loaded_cfg.tmux_summary_max_per_minute == 5
    config_module.save_config(loaded_cfg)
    again = config_module.load_config()
    assert again.tmux_summary_debounce_s == 20.0
    assert again.tmux_summary_max_concurrent == 1
    assert again.tmux_summary_max_per_minute == 5


# --- Regression tests for the E29-b verification findings -------------------


def test_pending_ignores_identical_phrase_regeneration(tmp_path, monkeypatch):
    """Finding 1: pending only reflects real changes (text, detail, light)."""
    clock = Clock(1000.0)
    state = {"text": "misma frase", "detail": "d"}
    panes = [_raw("%1", content="screen")]

    def phrase_fn(now_clock, ctx, summary):
        return Phrase(state["text"], generated_at=now_clock.now,
                      detail=state["detail"])

    fake_llm = FakeLLM(clock, phrase_fn=phrase_fn)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        assert _window(service)["summary_pending"] is False
        assert len(fake_llm.summary_calls) == 1

        # New screen: the phrase is regenerated at T2 with identical text.
        service.collector.panes = [_raw("%1", content="screen 2")]
        clock.now = 1100.0
        service.sweep_local()
        service.refresh_phrases()
        assert service._phrases["devbox/%1"].generated_at == 1100.0
        # Same text and detail: the phrase does not mark the window dirty.
        assert "devbox/lab/@1" not in service._summary_dirty
        calls = len(fake_llm.summary_calls)
        updated = _window(service)["summary_updated_at"]
        clock.now = 1200.0
        service.refresh_phrases()
        assert service._phrases["devbox/%1"].generated_at == 1200.0
        assert service.summary_pending_windows() == set()
        window = _window(service)
        assert window["summary_pending"] is False
        assert window["summary_updated_at"] == updated < 1200.0
        assert len(fake_llm.summary_calls) == calls

        # A real detail change marks it pending until the next regeneration.
        service.collector.panes = [_raw("%1", content="screen 3")]
        state["detail"] = "otro detalle"
        clock.now = 1300.0
        service._summary_last["devbox/lab/@1"] = 1295.0   # inside debounce
        service.sweep_local()
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == calls
        assert _window(service)["summary_pending"] is True
        clock.now = 1310.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == calls + 1
        assert _window(service)["summary_pending"] is False

        # A real text change too.
        service.collector.panes = [_raw("%1", content="screen 4")]
        state["text"] = "frase nueva"
        clock.now = 1320.0
        service.sweep_local()
        service.refresh_phrases()
        assert _window(service)["summary_pending"] is True
        clock.now = 1330.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == calls + 2
        assert _window(service)["summary_pending"] is False
    finally:
        store.close()


def _gated_service(monkeypatch, tmp_path, clock, windows, config,
                   phrase_state):
    gate = threading.Event()
    lock = threading.Lock()
    stats = {"inflight": 0, "peak": 0, "starts": []}
    panes = [_raw(f"%{i + 1}", widx=i, wid=f"@{i + 1}", wname=f"w{i}",
                  content=f"screen {i}") for i in range(windows)]

    def phrase_fn(now_clock, ctx, summary):
        return Phrase(f"{ctx[:12]} v{phrase_state['v']}",
                      generated_at=now_clock.now)

    def slow_summary(now_clock, client, window_name, texts):
        with lock:
            stats["inflight"] += 1
            stats["peak"] = max(stats["peak"], stats["inflight"])
            stats["starts"].append((now_clock.now, window_name))
        gate.wait(5.0)
        with lock:
            stats["inflight"] -= 1
        return Phrase("resumen " + window_name, generated_at=now_clock.now,
                      bullets=["b"], full_text="full", bullet_panes=[0])

    fake_llm = FakeLLM(clock, phrase_fn=phrase_fn, summary_fn=slow_summary)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            config=config, client=SimpleNamespace())
    service._summary_background = True   # as in the service loop
    return service, store, fake_llm, gate, stats


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def test_summaries_never_block_the_phrase_loop(tmp_path, monkeypatch):
    """Finding 2: a slow LLM does not stall refresh_phrases; caps hold."""
    clock = Clock(1000.0)
    phrase_state = {"v": 0}
    config = HubConfig(tmux_denylist_file="", tmux_summary_max_concurrent=2,
                       tmux_summary_max_per_minute=3,
                       tmux_summary_debounce_s=15.0)
    service, store, fake_llm, gate, stats = _gated_service(
        monkeypatch, tmp_path, clock, 4, config, phrase_state)
    try:
        service.sweep_local()
        started = time.monotonic()
        service.refresh_phrases()
        assert time.monotonic() - started < 1.0
        assert _wait_until(lambda: stats["inflight"] == 2)
        assert len(service._summary_inflight) == 2
        windows = service.document()["hosts"][0]["sessions"][0]["windows"]
        assert all(w["summary_pending"] for w in windows)

        # Further passes keep refreshing phrases while the calls hang, and
        # neither start more (no free capacity) nor restart in-flight ones.
        phrase_calls = len(fake_llm.phrase_calls)
        for step in range(1, 4):
            clock.now = 1000.0 + 5 * step
            phrase_state["v"] = step
            started = time.monotonic()
            service.refresh_phrases()
            assert time.monotonic() - started < 1.0
        assert len(fake_llm.phrase_calls) > phrase_calls
        assert len(fake_llm.summary_calls) == 2
        assert stats["peak"] == 2

        gate.set()
        service.wait_summaries(timeout=5.0)
        assert service._summary_inflight == set()

        # Free capacity again, but the per-minute cap (3) allows one more.
        clock.now = 1020.0
        service.refresh_phrases()
        service.wait_summaries(timeout=5.0)
        assert len(fake_llm.summary_calls) == 3
        clock.now = 1050.0
        service.refresh_phrases()
        service.wait_summaries(timeout=5.0)
        assert len(fake_llm.summary_calls) == 3
        clock.now = 1061.0
        service.refresh_phrases()
        service.wait_summaries(timeout=5.0)
        assert len(fake_llm.summary_calls) == 5
        assert stats["peak"] <= 2

        per_window = {}
        for moment, name in stats["starts"]:
            per_window.setdefault(name, []).append(moment)
        for name, moments in per_window.items():
            assert all(b - a >= 15.0 for a, b in zip(moments, moments[1:])), (
                name, moments)
    finally:
        gate.set()
        service.wait_summaries(timeout=5.0)
        store.close()


def test_summary_time_is_the_snapshot_and_late_change_stays_dirty(
        tmp_path, monkeypatch):
    """Finding 3: summary_updated_at is the snapshot time; a change that
    lands during the call keeps the window pending and dirty."""
    clock = Clock(1000.0)
    config = HubConfig(tmux_denylist_file="")
    service, store, fake_llm, gate, stats = _gated_service(
        monkeypatch, tmp_path, clock, 1, config, {"v": 0})
    tracker = LightTracker(clock)
    service._attention_tracker = tracker
    try:
        service.sweep_local()
        service.refresh_phrases()
        assert _wait_until(lambda: stats["inflight"] == 1)
        # While the call runs (30 s later): the pane's light changes.
        clock.now = 1030.0
        tracker.light = LIGHT_RED
        tracker.changed_at = 1030.0
        service.sweep_local()
        # Dirty, debounce elapsed and capacity free (2 - 1), but in flight:
        # never started twice.
        service.refresh_phrases()
        time.sleep(0.05)
        assert len(fake_llm.summary_calls) == 1
        assert stats["peak"] == 1
        gate.set()
        service.wait_summaries(timeout=5.0)
        window = _window(service)
        assert window["summary_updated_at"] == 1000.0
        assert window["summary_pending"] is True
        assert "devbox/lab/@1" in service._summary_dirty

        clock.now = 1035.0
        service.refresh_phrases()
        service.wait_summaries(timeout=5.0)
        assert len(fake_llm.summary_calls) == 2
        window = _window(service)
        assert window["summary_updated_at"] == 1035.0
        assert window["summary_pending"] is False
    finally:
        gate.set()
        service.wait_summaries(timeout=5.0)
        store.close()


def test_llm_failure_keeps_last_good_summary_and_retries_once(
        tmp_path, monkeypatch):
    """Finding 5: keep the good summary, flag the error, one retry only."""
    clock = Clock(1000.0)
    state = {"text": "uno", "fail": False}
    panes = [_raw("%1", role_label="ROL", content="screen")]

    def phrase_fn(now_clock, ctx, summary):
        return Phrase(state["text"], generated_at=now_clock.now)

    def summary_fn(now_clock, client, window_name, texts):
        if state["fail"]:
            raise RuntimeError("llm caído")
        return Phrase(f"resumen {state['text']}", generated_at=now_clock.now,
                      bullets=["bueno"], full_text="completo bueno",
                      bullet_panes=[0])

    fake_llm = FakeLLM(clock, phrase_fn=phrase_fn, summary_fn=summary_fn)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        good = _window(service)
        assert good["summary"] == "resumen uno"
        assert good["summary_revision"] == 1

        state.update(text="dos", fail=True)
        clock.now = 1015.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        window = _window(service)
        assert window["summary"] == "resumen uno"
        assert window["summary_bullets"] == ["ROL: bueno"]
        assert window["summary_full"] == "completo bueno"
        assert window["summary_revision"] == 1
        assert window["summary_updated_at"] == 1000.0
        assert window["summary_error"] == "llm caído"
        assert window["summary_pending"] is True
        assert store.load_summaries()["devbox/lab/@1"].text == "resumen uno"

        # Exactly one retry, after the debounce interval; no storm.
        for moment in range(1020, 1200, 5):
            clock.now = float(moment)
            service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 3
        window = _window(service)
        assert window["summary"] == "resumen uno"
        assert window["summary_pending"] is True

        # The LLM is back and a real change arrives: a fresh summary.
        state.update(text="tres", fail=False)
        clock.now = 1200.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 4
        window = _window(service)
        assert window["summary"] == "resumen tres"
        assert window["summary_revision"] == 2
        assert window["summary_error"] is None
        assert window["summary_pending"] is False
    finally:
        store.close()


def test_llm_failure_retry_recovers_without_new_change(tmp_path, monkeypatch):
    """Finding 5: the single retry can recover once the LLM is back."""
    clock = Clock(1000.0)
    state = {"fail": True}

    def summary_fn(now_clock, client, window_name, texts):
        if state["fail"]:
            raise RuntimeError("llm caído")
        return Phrase("resumen bueno", generated_at=now_clock.now,
                      bullets=["b"], full_text="f", bullet_panes=[0])

    fake_llm = FakeLLM(clock, summary_fn=summary_fn)
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm,
                            [_raw("%1", content="s")],
                            client=SimpleNamespace())
    try:
        service.sweep_local()
        service.refresh_phrases()
        window = _window(service)
        assert window["summary"].startswith("1 pane:")   # no good one yet
        assert window["summary_error"] == "llm caído"
        assert window["summary_pending"] is True
        state["fail"] = False
        clock.now = 1010.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 1
        clock.now = 1015.0
        service.refresh_phrases()
        assert len(fake_llm.summary_calls) == 2
        window = _window(service)
        assert window["summary"] == "resumen bueno"
        assert window["summary_error"] is None
        assert window["summary_pending"] is False
        assert window["summary_revision"] == 2
    finally:
        store.close()


def test_service_layer_masks_and_redacts_stored_bullets(tmp_path,
                                                        monkeypatch):
    """Finding 4 (service layer): what is stored is already masked."""
    clock = Clock(1000.0)
    token = "ghp_" + "b" * 24
    panes = [_raw("%1", wname="acme", path="/tmp/acme", content="acme",
                  role_label="ROL acme")]

    def summary_fn(now_clock, client, window_name, texts):
        return Phrase(f"resumen acme {token}", generated_at=now_clock.now,
                      bullets=[f"viñeta acme {token}"],
                      full_text=f"completo acme {token}", bullet_panes=[0])

    fake_llm = FakeLLM(clock, summary_fn=summary_fn)
    config = HubConfig(hide_project_names=True, tmux_denylist_file="")
    service, store = _setup(monkeypatch, tmp_path, clock, fake_llm, panes,
                            config=config, client=SimpleNamespace())
    saved = []
    original = store.save_summary

    def spy(key, summary):
        saved.append((summary.text, list(summary.bullets),
                      summary.full_text))
        return original(key, summary)
    store.save_summary = spy
    try:
        service.sweep_local()
        service.refresh_phrases()
        assert len(saved) == 1
        text, bullets, full = saved[0]
        blob = json.dumps([text, bullets, full], ensure_ascii=False)
        alias = masked_label("acme", True)
        assert "acme" not in blob.lower()
        assert token not in blob
        assert bullets[0].startswith("ROL " + alias)
        assert alias in full
    finally:
        store.close()


def _doc_window(summaries, hide=True, wname="acme"):
    raw = _raw("%1", wname=wname, path=f"/tmp/{wname}")
    views = [PaneView(raw, Signals("QUIETO", LIGHT_GREY),
                      Phrase("frase", generated_at=100.0))]
    doc = api_document([HostStatus("devbox", True)], views, summaries, {},
                       100.0, hide_project_names=hide)
    return doc["hosts"][0]["sessions"][0]["windows"][0]


def test_document_layer_masks_and_redacts_raw_summary_bullets():
    """Finding 4 (document layer): a raw stored summary is masked on read."""
    token = "ghp_" + "c" * 24
    summaries = {"devbox/lab/@1": Phrase(
        f"resumen acme {token}", generated_at=100.0,
        bullets=[f"ROL acme: viñeta acme {token}"],
        full_text=f"completo acme {token}", revision=1)}
    window = _doc_window(summaries)
    alias = masked_label("acme", True)
    blob = json.dumps([window["summary"], window["summary_bullets"],
                       window["summary_full"]], ensure_ascii=False)
    assert "acme" not in blob.lower()
    assert token not in blob
    assert "[REDACTADO]" in window["summary_bullets"][0]
    assert window["summary_bullets"][0].startswith(f"ROL {alias}:")
    assert alias in window["summary_full"]
    assert "[REDACTADO]" in window["summary_full"]


def test_bullets_and_full_are_cut_again_after_masking():
    """Finding 6: aliases longer than the real names are cut by word."""
    words = " ".join(["ab"] * 52)            # 155 characters
    full_words = " ".join(["ab"] * 132)      # 395 characters
    assert len(words) <= 160 and len(full_words) <= 400
    summaries = {"devbox/lab/@1": Phrase(
        "resumen ab", generated_at=100.0, bullets=[words, "corta"],
        full_text=full_words, revision=1)}
    window = _doc_window(summaries, wname="ab")
    alias = masked_label("ab", True)
    masked_bullet = " ".join([alias] * 52)
    masked_full = " ".join([alias] * 132)
    bullet = window["summary_bullets"][0]
    assert 0 < len(bullet) <= 160
    assert masked_bullet.startswith(bullet)
    assert masked_bullet[len(bullet)] == " "
    assert window["summary_bullets"][1] == "corta"
    full = window["summary_full"]
    assert 0 < len(full) <= 400
    assert masked_full.startswith(full)
    assert masked_full[len(full)] == " "
    assert "ab" not in full.replace(alias, "")


def test_summary_call_requests_enough_tokens_for_the_json_reply():
    """A live run showed the 200-token default truncating the v2 JSON."""
    from hub.tmux import llm as tmux_llm

    seen = {}

    class _Client:
        def complete(self, system, user, max_tokens=200):
            seen["max_tokens"] = max_tokens
            return "", "fake"

    tmux_llm.summary_for_window(_Client(), "w", ["una frase"])
    assert seen["max_tokens"] == tmux_llm.SUMMARY_MAX_TOKENS >= 600


def test_summary_prompt_forbids_speculation():
    """The v2 summary follows the Daily's no-speculation rule (facts only)."""
    from hub.tmux import llm as tmux_llm

    prompt = tmux_llm.SYSTEM_SUMMARY
    assert "no especules" in prompt
    for phrase in ("lo que sugiere", "probablemente", "parece que"):
        assert phrase in prompt
    assert "solo hechos" in prompt
