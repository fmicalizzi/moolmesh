"""hub.tmux.activity and /api/tmux/activity: live panel data."""
import json
from types import SimpleNamespace

from hub.config import masked_label
from hub.tmux.activity import activity_document
from hub.tmux.http import activity_payload, parse_since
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
        "changed_ago_s": 50, "text": "bash",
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
    assert len(feed) == 8
    by_key = {item["key"]: item for item in feed}
    assert "devbox/missing" not in by_key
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

    # Since None: only the last 30 minutes.
    recent_rows = [
        (now - 1900.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (now - 1700.0, "devbox/%2", STATE_WAITING, LIGHT_RED),
    ]
    default_doc = activity_document(recent_rows, views, now)
    assert [item["key"] for item in default_doc["feed"]] == ["devbox/%2"]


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


def test_activity_feed_caps_to_60_newest():
    now = 2000.0
    views = [_view("devbox/%1")]
    rows = [
        (1000.0 + i, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN)
        for i in range(70)
    ]
    feed = activity_document(rows, views, now)["feed"]
    assert len(feed) == 60
    assert feed[0]["ts"] == 1069.0 and feed[-1]["ts"] == 1010.0
    assert all(item["text"] == "empezó a trabajar" for item in feed)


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
