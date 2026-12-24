"""hub.tmux.activity and /api/tmux/activity: live panel data."""
import json
from types import SimpleNamespace

from hub.config import masked_label
from hub.tmux.activity import activity_document
from hub.tmux.http import (activity_payload, parse_before, parse_limit,
                            parse_since)
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR, STATE_IDLE,
                            STATE_STUCK, STATE_WAITING, HostStatus, PaneRaw,
                            PaneView, Phrase, Signals)
from hub.tmux.store import TmuxStore


def _view(key="devbox/%1", *, host="devbox", session="lab", widx=1,
          wname="acme", wid="@1", pidx=0, command="claude",
          state=STATE_IDLE, light=LIGHT_GREY, changed_at=0.0,
          phrase=None, private=False, category="agente"):
    pane_id = key.split("/", 1)[1] if "/" in key else key
    raw = PaneRaw(host=host, session=session, window_index=widx,
                  window_name=wname, window_id=wid, pane_id=pane_id,
                  pane_index=pidx, pid=100, command=command, path="/tmp/acme",
                  title="", active=True, dead=False, window_activity=100,
                  width=80, height=24)
    sig = Signals(state=state, light=light, reasons=[], content_hash="h",
                  changed_at=changed_at, project="acme", category=category,
                  private=private)
    ph = Phrase(text=phrase, generated_at=changed_at) if phrase is not None else None
    return PaneView(raw=raw, signals=sig, phrase=ph)


def test_activity_now_filters_sorts_caps_and_labels():
    now = 1000.0
    views = [
        _view("devbox/%1", changed_at=950.0, command="bash",
              category="shell_inactiva"),
        _view("devbox/%2", state=STATE_ACTIVE, light=LIGHT_GREEN,
              changed_at=0.0,
              phrase="uno dos tres cuatro cinco seis siete"),
        _view("devbox/%3", changed_at=900.0, phrase="viejo"),
        _view("devbox/%4", changed_at=941.0, light=LIGHT_RED,
              phrase="secreto", private=True),
    ]
    doc = activity_document([], views, now)
    assert doc["version"] == 1
    assert doc["generated_at"] == now
    labels = {item["key"]: item["label"] for item in doc["now"]}
    assert labels == {
        "devbox/%1": "acme",
        "devbox/%2": "acme",
        "devbox/%4": "oculto por privacidad",
    }
    texts = {item["key"]: item["text"] for item in doc["now"]}
    assert texts == {
        "devbox/%1": "bash",
        "devbox/%2": "uno dos tres cuatro cinco seis",
        "devbox/%4": "oculto por privacidad",
    }
    assert [item["key"] for item in doc["now"]] == [
        "devbox/%1", "devbox/%4", "devbox/%2"]
    first = doc["now"][0]
    assert first == {
        "key": "devbox/%1", "host": "devbox", "tmux_id": "1.0",
        "window": "1 · acme", "label": "acme", "category": "shell_inactiva",
        "light": LIGHT_GREY, "state": STATE_IDLE,
        "changed_ago_s": 50, "text": "bash", "typing": False,
    }
    assert doc["now"][1]["changed_ago_s"] == 59
    assert doc["now"][2]["changed_ago_s"] is None
    assert "devbox/%3" not in labels

    many = [
        _view(f"devbox/%{i}", state=STATE_ACTIVE, light=LIGHT_GREEN,
              changed_at=now - float(i), phrase=f"p{i}")
        for i in range(1, 16)
    ]
    capped = activity_document([], many, now)["now"]
    assert len(capped) == 12
    assert [item["changed_ago_s"] for item in capped] == list(range(1, 13))


def test_activity_feed_axis_transitions_labels_and_since():
    now = 1000.0
    views = [
        _view("devbox/%1", phrase=""),
        _view("devbox/%2", phrase=""),
        _view("devbox/%3", phrase=""),
        _view("devbox/%4", phrase=""),
        _view("devbox/%5", phrase=""),
        _view("devbox/%6", phrase=""),
        _view("devbox/%7", phrase="privado", private=True),
        _view("devbox/%8", wname="quiet", phrase=""),
    ]
    rows = [
        # previous rows (before since=500) give the previous light
        (100.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (100.0, "devbox/%2", STATE_ACTIVE, LIGHT_GREEN),
        (100.0, "devbox/%3", STATE_IDLE, LIGHT_AMBER),
        (100.0, "devbox/%5", STATE_WAITING, LIGHT_RED),
        (100.0, "devbox/%6", STATE_WAITING, LIGHT_RED),
        (900.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (901.0, "devbox/%2", STATE_IDLE, LIGHT_AMBER),
        (902.0, "devbox/%3", STATE_IDLE, LIGHT_GREY),
        (903.0, "devbox/%4", STATE_WAITING, LIGHT_RED),
        (904.0, "devbox/%5", STATE_IDLE, LIGHT_GREY),
        (905.0, "devbox/%6", STATE_ERROR, LIGHT_AMBER),
        (906.0, "devbox/%7", STATE_IDLE, LIGHT_GREY),
        (907.0, "devbox/%8", STATE_IDLE, LIGHT_GREY),
        (908.0, "devbox/missing", STATE_ACTIVE, LIGHT_GREEN),
    ]
    doc = activity_document(rows, views, now, since=500.0)
    feed = doc["feed"]
    assert [item["ts"] for item in feed] == sorted(
        [item["ts"] for item in feed], reverse=True)
    assert len(feed) == 9
    by_key = {item["key"]: item for item in feed}
    assert by_key["devbox/missing"]["kind"] == "estado"
    assert by_key["devbox/missing"]["text"] == "empezó a trabajar"
    assert by_key["devbox/%1"]["text"] == "empezó a trabajar"
    assert by_key["devbox/%2"]["text"] == "terminó"
    assert by_key["devbox/%3"]["text"] == "visto"
    assert by_key["devbox/%4"]["text"] == "te necesita"
    assert by_key["devbox/%5"]["text"] == "pasó a quieto"
    assert by_key["devbox/%6"]["text"] == "error al final"
    assert by_key["devbox/%7"]["text"] == "oculto por privacidad"
    assert by_key["devbox/%7"]["label"] == "oculto por privacidad"
    assert by_key["devbox/%8"]["label"] == "quiet"
    assert by_key["devbox/%1"]["label"] == "acme"
    assert by_key["devbox/%1"]["category"] == "agente"
    entry = by_key["devbox/%1"]
    assert entry["ago_s"] == 100
    assert entry["host"] == "devbox" and entry["tmux_id"] == "1.0"
    assert entry["window"] == "1 · acme" and entry["light"] == LIGHT_GREEN
    assert entry["state"] == STATE_ACTIVE

    # Since None: the last 24 hours by default (both rows here).
    recent_rows = [
        (now - 5000.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (now - 4100.0, "devbox/%2", STATE_WAITING, LIGHT_RED),
    ]
    default_doc = activity_document(recent_rows, views, now)
    assert [item["key"] for item in default_doc["feed"]] == [
        "devbox/%2", "devbox/%1"]
    hour_doc = activity_document(recent_rows, views, now, feed_hours=1)
    assert hour_doc["feed"] == [] and hour_doc["last"] is not None


def test_activity_muted_excludes_now_and_feed():
    now = 1000.0
    views = [
        _view("devbox/%1", wname="acme", state=STATE_ACTIVE,
              light=LIGHT_GREEN, changed_at=now - 5.0),
        _view("devbox/%2", wname="quiet", state=STATE_ACTIVE,
              light=LIGHT_GREEN, changed_at=now - 5.0),
    ]
    rows = [
        (900.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (901.0, "devbox/%2", STATE_ACTIVE, LIGHT_GREEN),
    ]
    doc = activity_document(rows, views, now, muted={"devbox:lab:quiet"})
    assert [item["key"] for item in doc["now"]] == ["devbox/%1"]
    assert [item["key"] for item in doc["feed"]] == ["devbox/%1"]


def test_activity_hide_project_names_masks_label_and_window():
    now = 1000.0
    views = [
        _view("devbox/%1", wname="cliente-secreto", state=STATE_ACTIVE,
              light=LIGHT_GREEN, changed_at=990.0, command="npm test"),
        _view("devbox/%2", wname="proyecto-privado", widx=2, command="bash",
              state=STATE_ACTIVE, light=LIGHT_GREEN, changed_at=980.0,
              private=True),
    ]
    rows = [
        (900.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (901.0, "devbox/%2", STATE_IDLE, LIGHT_GREY),
    ]
    doc = activity_document(rows, views, now, hide_project_names=True)
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True)
    assert "cliente-secreto" not in raw
    assert "proyecto-privado" not in raw
    masked = masked_label("cliente-secreto", True)
    assert masked.startswith("hidden:")
    assert doc["now"][0]["label"] == masked
    assert doc["now"][0]["window"] == "1 · " + masked
    feed1 = [e for e in doc["feed"] if e["key"] == "devbox/%1"][0]
    assert feed1["label"] == masked
    assert feed1["window"] == "1 · " + masked
    assert doc["now"][1]["label"] == "oculto por privacidad"
    assert doc["now"][1]["window"] == "2 · " + masked_label("proyecto-privado", True)

    plain = activity_document(rows, views, now)
    assert plain["now"][0]["label"] == "cliente-secreto"
    assert plain["now"][0]["window"] == "1 · cliente-secreto"


def test_activity_feed_caps_to_limit_newest():
    now = 2000.0
    views = [_view("devbox/%1")]
    rows = [
        (1000.0 + i, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN)
        for i in range(70)
    ]
    doc = activity_document(rows, views, now)
    feed = doc["feed"]
    assert len(feed) == 70 and doc["more"] is False
    assert feed[0]["ts"] == 1069.0 and feed[-1]["ts"] == 1000.0
    assert all(item["text"] == "empezó a trabajar" for item in feed)

    capped = activity_document(rows, views, now, limit=60)
    assert len(capped["feed"]) == 60 and capped["more"] is True
    assert capped["feed"][0]["ts"] == 1069.0
    assert capped["feed"][-1]["ts"] == 1010.0


def test_store_load_history_filters_by_ts_and_orders(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        for ts in (30.0, 10.0, 20.0):
            store._conn.execute(
                "INSERT INTO history (ts, key, state, light) VALUES (?, ?, ?, ?)",
                (ts, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN))
        store._conn.commit()
        rows = store.load_history(15.0)
        assert rows == [
            (20.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
            (30.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        ]
    finally:
        store.close()


def test_activity_endpoint_with_temporary_store(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        view = _view("devbox/%1", state=STATE_ACTIVE, light=LIGHT_GREEN,
                     changed_at=980.0)
        store.save_sweep(
            [HostStatus("devbox", True, "ok", "", scanned_at=995.0)],
            [(view.raw, view.signals)], now=990.0)
        store.save_phrase("devbox/%1", Phrase(
            text="Claude trabaja en acme", generated_at=985.0))
        service = SimpleNamespace(store=store)

        doc = activity_payload(service, "", now=1000.0)
        assert doc["version"] == 1 and doc["generated_at"] == 1000.0
        assert doc["now"][0]["key"] == "devbox/%1"
        assert doc["now"][0]["label"] == "acme"
        assert doc["now"][0]["text"] == "Claude trabaja en acme"
        assert doc["feed"][0]["ts"] == 990.0
        assert doc["feed"][0]["text"] == "empezó a trabajar"

        assert activity_payload(service, "since=995", now=1000.0)["feed"] == []
        # Invalid since is ignored.
        assert activity_payload(service, "since=abc", now=1000.0)["feed"]
        assert parse_since("since=nan") is None
        assert parse_since("since=999.5") == 999.5
    finally:
        store.close()


def test_activity_history_pagination_last_more_and_feed_events():
    now = 1_000_000.0
    view = _view("devbox/%1", wname="acme", state=STATE_IDLE, light=LIGHT_GREY)
    old_ts = now - 48 * 3600
    rows = [
        (old_ts, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 300.0, "devbox/%1", STATE_IDLE, LIGHT_AMBER),
        (now - 200.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 100.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
    ]
    doc = activity_document(rows, [view], now)
    assert [e["ts"] for e in doc["feed"]] == [now - 100.0, now - 200.0,
                                              now - 300.0]
    assert doc["more"] is False
    assert doc["last"] == {"label": "acme", "tmux_id": "1.0", "ago_s": 100}
    assert all(e["kind"] == "estado" for e in doc["feed"])

    old_doc = activity_document(
        [(old_ts, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN)], [view], now)
    assert old_doc["feed"] == []
    assert old_doc["last"] == {"label": "acme", "tmux_id": "1.0",
                               "ago_s": 172800}
    assert old_doc["more"] is False

    limited = activity_document(rows, [view], now, limit=1)
    assert len(limited["feed"]) == 1 and limited["more"] is True
    paged = activity_document(rows, [view], now, before=now - 200.0,
                              limit=10)
    assert [e["ts"] for e in paged["feed"]] == [now - 300.0, old_ts]
    since_doc = activity_document(rows, [view], now, since=now - 250.0)
    assert [e["ts"] for e in since_doc["feed"]] == [now - 100.0,
                                                    now - 200.0]


def test_activity_feed_rows_missing_pane_metadata_kinds_and_hide():
    now = 1000.0
    view = _view("devbox/%1", wname="globex", state=STATE_ACTIVE,
                 light=LIGHT_GREEN, changed_at=990.0)
    feed_rows = [
        {"ts": 950.0, "pane_key": "devbox/%9", "kind": "frase",
         "text": "Trabaja en globex 10.2", "window_key": "devbox:lab:globex",
         "category": "agente", "tmux_id": "2.3"},
        {"ts": 960.0, "pane_key": "devbox/%9", "kind": "escribiendo",
         "text": "", "window_key": "devbox:lab:globex",
         "category": "agente", "tmux_id": "2.3"},
    ]
    history = [(940.0, "devbox/%9", STATE_WAITING, LIGHT_RED)]
    doc = activity_document(history, [view], now, feed_rows=feed_rows)
    assert [e["kind"] for e in doc["feed"]] == [
        "escribiendo", "frase", "estado"]
    typing_entry = doc["feed"][0]
    assert typing_entry["text"] == "tú escribiendo"
    frase = doc["feed"][1]
    assert frase["text"] == "Trabaja en globex 10.2"
    assert frase["label"] == "globex" and frase["tmux_id"] == "2.3"
    assert frase["category"] == "agente"
    assert frase["window"] == "2 · globex"
    estado = doc["feed"][2]
    assert estado["label"] == "globex"
    assert estado["tmux_id"] == "2.3" and estado["category"] == "agente"
    assert estado["window"] == "2 · globex"
    assert doc["last"] == {"label": "globex", "tmux_id": "2.3", "ago_s": 40}
    for entry in doc["feed"]:
        for field in ("ts", "key", "kind", "label", "category", "tmux_id",
                      "window", "light", "text"):
            assert field in entry

    hidden = activity_document(history, [view], now, feed_rows=feed_rows,
                               hide_project_names=True)
    raw = json.dumps(hidden, ensure_ascii=False).lower()
    assert "globex" not in raw
    masked = masked_label("globex", True)
    assert hidden["feed"][1]["label"] == masked
    assert hidden["feed"][1]["window"] == "2 · " + masked
    assert masked in hidden["feed"][1]["text"]

    muted = activity_document(history, [view], now, feed_rows=feed_rows,
                              muted={"devbox:lab:globex"})
    assert muted["feed"] == [] and muted["now"] == []
    assert muted["last"] is None


def test_activity_now_includes_typing_pane_and_fixed_text():
    now = 1000.0
    view = _view("devbox/%1", changed_at=100.0, state=STATE_IDLE,
                 light=LIGHT_AMBER)
    view.attention = SimpleNamespace(light=LIGHT_GREEN, typing=True)
    doc = activity_document([], [view], now)
    assert len(doc["now"]) == 1
    item = doc["now"][0]
    assert item["typing"] is True
    assert item["text"] == "tú escribiendo"
    assert item["light"] == LIGHT_GREEN


def test_parse_before_and_limit_and_feed_endpoint(tmp_path):
    assert parse_before("before=999.5") == 999.5
    assert parse_before("before=nan") is None
    assert parse_before("") is None
    assert parse_limit("limit=10") == 10
    assert parse_limit("limit=1000") == 500
    assert parse_limit("") == 100
    assert parse_limit("limit=nope") == 100
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        now = 1_000_000.0
        store.add_feed_event(now - 100.0, "devbox/%9", "frase", "hola",
                             "devbox:lab:acme", "agente", "1.2")
        store.add_feed_event(now - 200.0, "devbox/%9", "escribiendo",
                             "tú escribiendo", "devbox:lab:acme",
                             "agente", "1.2")
        service = SimpleNamespace(
            store=store,
            config=SimpleNamespace(tmux_feed_hours=1, tmux_history_days=7,
                                   hide_project_names=False))
        doc = activity_payload(service, "", now=now)
        assert [e["ts"] for e in doc["feed"]] == [now - 100.0, now - 200.0]
        assert doc["more"] is False
        assert doc["last"] == {"label": "acme", "tmux_id": "1.2", "ago_s": 100}
        page = activity_payload(
            service, f"before={now - 100.0}&limit=1", now=now)
        assert [e["ts"] for e in page["feed"]] == [now - 200.0]
        assert page["more"] is False
    finally:
        store.close()


def _with_attention(view, attention="nada", light=LIGHT_GREY, typing=False):
    view.attention = SimpleNamespace(light=light, attention=attention,
                                     typing=typing)
    return view


def test_activity_attention_filter_excludes_monitor_and_non_attention():
    now = 1_000_000.0
    monitor = _with_attention(
        _view("devbox/%1", wname="monitor", category="monitor_sistema",
              state=STATE_ACTIVE, light=LIGHT_GREEN, changed_at=now - 1.0))
    agent = _with_attention(
        _view("devbox/%2", wname="acme", category="agente",
              state=STATE_IDLE, light=LIGHT_GREY, changed_at=now - 100.0))
    old_ts = now - 3 * 86400.0
    rows = [
        (old_ts, "devbox/%2", STATE_WAITING, LIGHT_RED),
        (old_ts + 1.0, "devbox/%2", STATE_IDLE, LIGHT_GREY),
        (now - 500.0, "devbox/%1", STATE_WAITING, LIGHT_RED),
        (now - 400.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 300.0, "devbox/%2", STATE_ACTIVE, LIGHT_GREEN),
        (now - 200.0, "devbox/%2", STATE_IDLE, LIGHT_GREY),
    ]
    feed_rows = [
        {"ts": now - 30.0, "pane_key": "devbox/%2", "kind": "frase",
         "text": "frase del agente", "window_key": "devbox:lab:acme",
         "category": "agente", "tmux_id": "0.1"},
        {"ts": now - 20.0, "pane_key": "devbox/%2", "kind": "indicacion",
         "text": "📨 recibió indicación (tuya)", "window_key": "devbox:lab:acme",
         "category": "agente", "tmux_id": "0.1"},
    ]
    doc = activity_document(
        rows, [monitor, agent], now, feed_rows=feed_rows,
        attention=True,
        hide_cats=["monitor_sistema", "monitor_flujo"])
    assert doc["feed"] == []
    assert doc["now"] == []
    assert doc["last"] == {"label": "acme", "tmux_id": "1.0",
                           "ago_s": int(now - (old_ts + 1.0))}
    assert doc["last_attention"] == {"label": "acme", "tmux_id": "1.0",
                                     "ago_s": int(now - old_ts)}

    unfiltered = activity_document(
        rows, [monitor, agent], now, feed_rows=feed_rows)
    assert any(e["key"] == "devbox/%1" for e in unfiltered["feed"])


def test_activity_attention_filter_keeps_red_amber_and_resolutions():
    now = 5000.0
    agent = _with_attention(
        _view("devbox/%1", wname="acme", state=STATE_IDLE,
              light=LIGHT_RED, changed_at=now - 10.0),
        attention="te_necesita", light=LIGHT_RED)
    monitor = _with_attention(
        _view("devbox/%2", wname="monitor", category="monitor_sistema",
              state=STATE_IDLE, light=LIGHT_GREY, changed_at=now - 50.0))
    rows = [
        (now - 600.0, "devbox/%1", STATE_WAITING, LIGHT_RED),
        (now - 500.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (now - 450.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 400.0, "devbox/%1", STATE_IDLE, LIGHT_AMBER),
        (now - 300.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (now - 200.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 100.0, "devbox/%1", STATE_ERROR, LIGHT_RED),
    ]
    doc = activity_document(rows, [agent, monitor], now, attention=True)
    assert [e["ts"] for e in doc["feed"]] == [
        now - 100.0, now - 300.0, now - 400.0, now - 500.0, now - 600.0]
    by_ts = {e["ts"]: e for e in doc["feed"]}
    assert by_ts[now - 600.0]["text"] == "te necesita"
    assert by_ts[now - 500.0]["text"] == "resuelto"
    assert by_ts[now - 400.0]["text"] == "terminó"
    assert by_ts[now - 300.0]["text"] == "visto"
    assert by_ts[now - 100.0]["text"] == "te necesita"
    assert all(e["kind"] == "estado" for e in doc["feed"])
    assert [item["key"] for item in doc["now"]] == ["devbox/%1"]


def test_activity_kinds_hide_labels_only_label_and_combined_filters():
    now = 5000.0
    one = _with_attention(
        _view("devbox/%1", wname="acme", category="agente",
              state=STATE_IDLE, light=LIGHT_AMBER, changed_at=now - 10.0),
        attention="para_revisar", light=LIGHT_AMBER)
    two = _with_attention(
        _view("devbox/%2", wname="globex", category="monitor_flujo",
              state=STATE_IDLE, light=LIGHT_AMBER, changed_at=now - 20.0),
        attention="para_revisar", light=LIGHT_AMBER)
    feed_rows = [
        {"ts": now - 50.0, "pane_key": "devbox/%1", "kind": "frase",
         "text": "frase acme", "window_key": "devbox:lab:acme",
         "category": "agente", "tmux_id": "0.0"},
        {"ts": now - 40.0, "pane_key": "devbox/%1", "kind": "indicacion",
         "text": "📨 recibió indicación (tuya)", "window_key": "devbox:lab:acme",
         "category": "agente", "tmux_id": "0.0"},
        {"ts": now - 30.0, "pane_key": "devbox/%2", "kind": "frase",
         "text": "frase globex", "window_key": "devbox:lab:globex",
         "category": "monitor_flujo", "tmux_id": "0.1"},
    ]
    rows = [(now - 60.0, "devbox/%1", STATE_IDLE, LIGHT_AMBER),
            (now - 55.0, "devbox/%2", STATE_IDLE, LIGHT_AMBER)]
    only_kinds = activity_document(rows, [one, two], now,
                                   feed_rows=feed_rows,
                                   kinds=["frase", "indicacion"])
    assert {e["kind"] for e in only_kinds["feed"]} == {"frase", "indicacion"}
    assert len(only_kinds["feed"]) == 3

    hidden_cat = activity_document(rows, [one, two], now,
                                   feed_rows=feed_rows,
                                   hide_cats=["monitor_flujo"])
    assert "globex" not in [e["label"] for e in hidden_cat["feed"]]
    assert "devbox/%2" not in [e["key"] for e in hidden_cat["feed"]]
    assert "globex" not in [i["label"] for i in hidden_cat["now"]]

    hidden_label = activity_document(rows, [one, two], now,
                                     feed_rows=feed_rows,
                                     hide_labels=["acme"])
    assert all(e["label"] != "acme" for e in hidden_label["feed"])
    assert all(i["label"] != "acme" for i in hidden_label["now"])

    only = activity_document(rows, [one, two], now, feed_rows=feed_rows,
                             only_label="globex")
    assert {e["label"] for e in only["feed"]} == {"globex"}
    assert [i["label"] for i in only["now"]] == ["globex"]

    paged = activity_document(rows, [one, two], now, feed_rows=feed_rows,
                              hide_cats=["agente"], limit=1)
    assert len(paged["feed"]) == 1
    assert paged["last"]["label"] == "globex"
    assert paged["last_attention"]["label"] == "globex"
    older = activity_document(rows, [one, two], now, feed_rows=feed_rows,
                              hide_cats=["agente"], before=now - 30.0,
                              limit=10)
    assert [e["key"] for e in older["feed"]] == ["devbox/%2"]


def test_activity_endpoint_parses_filters(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        now = 1_000_000.0
        store.save_sweep(
            [HostStatus("devbox", True, "ok", "", now)],
            [(_view("devbox/%1", wname="acme", category="agente").raw,
              Signals(state=STATE_IDLE, light=LIGHT_GREY, reasons=[],
                      content_hash="h", changed_at=now - 5.0,
                      category="agente")),
             (_view("devbox/%2", wname="monitor",
                    category="monitor_sistema").raw,
              Signals(state=STATE_IDLE, light=LIGHT_GREEN, reasons=[],
                      content_hash="h2", changed_at=now - 5.0,
                      category="monitor_sistema"))],
            now=now)
        store.add_feed_event(now - 10.0, "devbox/%1", "frase", "hola",
                             "devbox:lab:acme", "agente", "0.0")
        store.add_feed_event(now - 20.0, "devbox/%2", "frase", "monitor",
                             "devbox:lab:monitor", "monitor_sistema", "0.1")
        service = SimpleNamespace(store=store, config=SimpleNamespace(
            tmux_feed_hours=24, tmux_history_days=7,
            hide_project_names=False))
        doc = activity_payload(
            service,
            "attention=1&hide_cats=monitor_sistema,monitor_flujo", now=now)
        assert doc["feed"] == []
        assert doc["now"] == []
        assert doc["last"] is None and doc["last_attention"] is None
        kinds = activity_payload(service, "kinds=frase&only_label=acme",
                                 now=now)
        assert {e["text"] for e in kinds["feed"]} == {"hola"}
        hidden = activity_payload(service, "hide_labels=acme", now=now)
        assert {e["label"] for e in hidden["feed"]} == {"monitor"}
        # history (estado) is filtered too
        state = activity_payload(service, "kinds=estado&limit=5", now=now)
        assert len(state["feed"]) >= 2
    finally:
        store.close()


def _typing_attention(typing=True, attention="nada"):
    return SimpleNamespace(light=LIGHT_GREY, attention=attention,
                           typing=typing, activity="quieto")


def test_typing_pane_is_in_now_without_screen_changes():
    view = _view(changed_at=0.0)  # nothing changed on screen
    view.attention = _typing_attention()
    doc = activity_document([], [view], 1000.0)
    assert [item["text"] for item in doc["now"]] == ["tú escribiendo"]
    assert doc["now"][0]["typing"] is True


def test_typing_stays_in_now_with_the_attention_filter():
    typing = _view("devbox/%1", changed_at=0.0)
    typing.attention = _typing_attention()
    review = _view("devbox/%2", pidx=1, changed_at=0.0)
    review.attention = _typing_attention(typing=False, attention="para_revisar")
    idle = _view("devbox/%3", pidx=2, changed_at=995.0)
    idle.attention = _typing_attention(typing=False)
    doc = activity_document([], [typing, review, idle], 1000.0, attention=True)
    assert [item["key"] for item in doc["now"]] == ["devbox/%1", "devbox/%2"]


def test_typing_respects_category_filter_and_leaves_when_it_stops():
    view = _view(changed_at=0.0, category="agente")
    view.attention = _typing_attention()
    assert activity_document([], [view], 1000.0, hide_cats=["agente"])["now"] == []
    view.attention = _typing_attention(typing=False)
    assert activity_document([], [view], 1000.0)["now"] == []


def test_activity_payload_takes_live_attention_from_the_service(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        view = _view(changed_at=0.0)
        store.save_sweep([HostStatus("devbox", True, "ok", "", 1000.0)],
                         [(view.raw, view.signals)], 1000.0)
        service = SimpleNamespace(
            store=store,
            live_attention=lambda: {"devbox/%1": _typing_attention()})
        doc = activity_payload(service, "", now=1000.0)
        assert [item["text"] for item in doc["now"]] == ["tú escribiendo"]
        doc = activity_payload(service, "attention=1", now=1000.0)
        assert [item["key"] for item in doc["now"]] == ["devbox/%1"]
    finally:
        store.close()


def test_activity_hide_hosts_and_only_host_filter_now_feed_and_pages():
    now = 5000.0
    views = [
        _view("devbox/%1", host="devbox", wname="acme", state=STATE_ACTIVE,
              light=LIGHT_GREEN, changed_at=now - 5.0),
        _view("laptop/%1", host="laptop", wname="acme", state=STATE_ACTIVE,
              light=LIGHT_GREEN, changed_at=now - 10.0),
        _view("buildbox/%1", host="buildbox", wname="globex",
              state=STATE_ACTIVE, light=LIGHT_GREEN, changed_at=now - 15.0),
    ]
    rows = [
        (now - 100.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 90.0, "laptop/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 80.0, "buildbox/%1", STATE_ACTIVE, LIGHT_GREEN),
    ]
    feed_rows = [
        {"ts": now - 70.0, "pane_key": "laptop/%1", "kind": "frase",
         "text": "frase laptop", "window_key": "laptop:lab:acme",
         "category": "agente", "tmux_id": "1.0"},
        {"ts": now - 60.0, "pane_key": "devbox/%1", "kind": "frase",
         "text": "frase devbox", "window_key": "devbox:lab:acme",
         "category": "agente", "tmux_id": "1.0"},
    ]

    doc = activity_document(rows, views, now, feed_rows=feed_rows,
                            hide_hosts=["laptop"])
    assert {item["host"] for item in doc["now"]} == {"devbox", "buildbox"}
    assert {entry["host"] for entry in doc["feed"]} == {
        "devbox", "buildbox"}
    assert doc["last"] == {"label": "acme", "tmux_id": "1.0",
                           "ago_s": 60}

    only = activity_document(rows, views, now, feed_rows=feed_rows,
                             only_host="laptop")
    assert {item["host"] for item in only["now"]} == {"laptop"}
    assert {entry["host"] for entry in only["feed"]} == {"laptop"}
    assert only["last"]["label"] == "acme"

    paged = activity_document(rows, views, now, feed_rows=feed_rows,
                              hide_hosts=["laptop"], limit=1)
    assert len(paged["feed"]) == 1 and paged["more"] is True
    assert paged["feed"][0]["host"] == "devbox"

    older = activity_document(rows, views, now, feed_rows=feed_rows,
                              hide_hosts=["laptop"], before=now - 70.0,
                              limit=10)
    assert [entry["ts"] for entry in older["feed"]] == [
        now - 80.0, now - 100.0]
    older_only = activity_document(rows, views, now,
                                    feed_rows=feed_rows,
                                    only_host="buildbox", before=now - 70.0)
    assert [entry["host"] for entry in older_only["feed"]] == ["buildbox"]


def test_activity_host_scoped_labels_and_host_kept_when_names_hidden():
    now = 5000.0
    views = [
        _view("devbox/%1", host="devbox", wname="acme",
              state=STATE_ACTIVE, light=LIGHT_GREEN,
              changed_at=now - 5.0, phrase="frase acme"),
        _view("laptop/%1", host="laptop", wname="acme",
              state=STATE_ACTIVE, light=LIGHT_GREEN,
              changed_at=now - 5.0, phrase="frase acme"),
        _view("buildbox/%1", host="buildbox", wname="globex",
              state=STATE_ACTIVE, light=LIGHT_GREEN, changed_at=now - 5.0),
    ]
    rows = [
        (now - 100.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 90.0, "laptop/%1", STATE_ACTIVE, LIGHT_GREEN),
        (now - 80.0, "buildbox/%1", STATE_ACTIVE, LIGHT_GREEN),
    ]

    scoped = activity_document(rows, views, now,
                               hide_labels=["devbox/acme"])
    assert {item["key"] for item in scoped["now"]} == {
        "laptop/%1", "buildbox/%1"}
    assert {entry["key"] for entry in scoped["feed"]} == {
        "laptop/%1", "buildbox/%1"}

    all_hosts = activity_document(rows, views, now, hide_labels=["acme"])
    assert {entry["key"] for entry in all_hosts["feed"]} == {"buildbox/%1"}

    only = activity_document(rows, views, now,
                             only_label="laptop/acme")
    assert {item["key"] for item in only["now"]} == {"laptop/%1"}
    assert {entry["key"] for entry in only["feed"]} == {"laptop/%1"}

    only_plain = activity_document(rows, views, now, only_label="acme")
    assert {entry["host"] for entry in only_plain["feed"]} == {
        "devbox", "laptop"}

    masked = activity_document(rows, views, now, hide_project_names=True)
    assert {item["host"] for item in masked["now"]} == {
        "devbox", "laptop", "buildbox"}
    assert {entry["host"] for entry in masked["feed"]} == {
        "devbox", "laptop", "buildbox"}
    assert all(item["label"].startswith("hidden:")
               for item in masked["now"])
    assert all(entry["label"].startswith("hidden:")
               for entry in masked["feed"])
    raw = json.dumps(masked, ensure_ascii=False, sort_keys=True)
    assert "acme" not in raw and "globex" not in raw
    assert "devbox" in raw and "laptop" in raw and "buildbox" in raw


def test_activity_endpoint_parses_host_filters_and_host_scoped_labels(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        now = 1_000_000.0
        views = [
            _view("devbox/%1", host="devbox", wname="acme",
                  category="agente"),
            _view("laptop/%1", host="laptop", wname="acme",
                  category="agente"),
        ]
        store.save_sweep(
            [HostStatus("devbox", True, "ok", "", now),
             HostStatus("laptop", False, "ok", "", now)],
            [(view.raw, Signals(state=STATE_IDLE, light=LIGHT_GREY,
                                reasons=[], content_hash="h",
                                changed_at=now - 5.0, category="agente"))
             for view in views],
            now=now)
        store.add_feed_event(now - 10.0, "devbox/%1", "frase", "hola devbox",
                             "devbox:lab:acme", "agente", "1.0")
        store.add_feed_event(now - 20.0, "laptop/%1", "frase", "hola laptop",
                             "laptop:lab:acme", "agente", "1.0")
        service = SimpleNamespace(store=store, config=SimpleNamespace(
            tmux_feed_hours=24, tmux_history_days=7,
            hide_project_names=False))

        hidden = activity_payload(service, "hide_hosts=laptop", now=now)
        assert {item["host"] for item in hidden["now"]} == {"devbox"}
        assert {entry["host"] for entry in hidden["feed"]} == {"devbox"}

        only = activity_payload(service, "only_host=laptop", now=now)
        assert {item["host"] for item in only["now"]} == {"laptop"}
        assert {entry["host"] for entry in only["feed"]} == {"laptop"}

        scoped = activity_payload(service, "hide_labels=devbox%2Facme",
                                  now=now)
        assert {entry["host"] for entry in scoped["feed"]} == {"laptop"}

        only_label = activity_payload(service, "only_label=devbox%2Facme",
                                      now=now)
        assert {entry["host"] for entry in only_label["feed"]} == {"devbox"}
    finally:
        store.close()


def test_filter_mute_and_order_keys_do_not_cross_hosts():
    from hub.tmux.service import order_scope, window_mute_key
    assert window_mute_key("devbox", "lab", "acme") == "devbox:lab:acme"
    assert window_mute_key("laptop", "lab", "acme") == "laptop:lab:acme"
    assert (window_mute_key("devbox", "lab", "acme")
            != window_mute_key("laptop", "lab", "acme"))
    assert order_scope("devbox", "lab") == "devbox:lab"
    assert order_scope("laptop", "lab") == "laptop:lab"
    assert order_scope("devbox", "lab") != order_scope("laptop", "lab")
