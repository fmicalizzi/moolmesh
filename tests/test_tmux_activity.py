"""hub.tmux.activity and /api/tmux/activity: live panel data."""
from types import SimpleNamespace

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
          phrase=None, private=False):
    pane_id = key.split("/", 1)[1] if "/" in key else key
    raw = PaneRaw(host=host, session=session, window_index=widx,
                  window_name=wname, window_id=wid, pane_id=pane_id,
                  pane_index=pidx, pid=100, command=command, path="/tmp/acme",
                  title="", active=True, dead=False, window_activity=100,
                  width=80, height=24)
    sig = Signals(state=state, light=light, reasons=[], content_hash="h",
                  changed_at=changed_at, project="acme", private=private)
    ph = Phrase(text=phrase, generated_at=changed_at) if phrase is not None else None
    return PaneView(raw=raw, signals=sig, phrase=ph)


def test_activity_now_filters_sorts_caps_and_labels():
    now = 1000.0
    views = [
        _view("devbox/%1", changed_at=950.0, command="bash"),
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
        "devbox/%1": "bash",
        "devbox/%2": "uno dos tres cuatro cinco seis",
        "devbox/%4": "oculto por privacidad",
    }
    assert [item["key"] for item in doc["now"]] == [
        "devbox/%1", "devbox/%4", "devbox/%2"]
    first = doc["now"][0]
    assert first == {
        "key": "devbox/%1", "host": "devbox", "tmux_id": "1.0",
        "window": "1 · acme", "light": LIGHT_GREY, "state": STATE_IDLE,
        "changed_ago_s": 50, "label": "bash",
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


def test_activity_feed_labels_transitions_and_since():
    now = 1000.0
    views = [
        _view("devbox/%1", phrase=""),
        _view("devbox/%2", phrase=""),
        _view("devbox/%3", phrase=""),
        _view("devbox/%4", phrase=""),
        _view("devbox/%5", phrase=""),
        _view("devbox/%6", phrase=""),
        _view("devbox/%7", phrase=""),
        _view("devbox/%8", phrase=""),
        _view("devbox/%9", phrase="privado", private=True),
    ]
    rows = [
        (100.0, "devbox/%1", STATE_ACTIVE, LIGHT_GREEN),
        (100.0, "devbox/%6", STATE_IDLE, LIGHT_GREY),
        (100.0, "devbox/%7", STATE_WAITING, LIGHT_RED),
        (900.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (901.0, "devbox/%2", STATE_WAITING, LIGHT_RED),
        (902.0, "devbox/%3", STATE_ERROR, LIGHT_RED),
        (903.0, "devbox/%4", STATE_STUCK, LIGHT_RED),
        (904.0, "devbox/%5", STATE_DEAD, LIGHT_RED),
        (905.0, "devbox/%6", STATE_ACTIVE, LIGHT_GREEN),
        (906.0, "devbox/%7", STATE_IDLE, LIGHT_GREY),
        (907.0, "devbox/%8", "RARO", LIGHT_AMBER),
        (908.0, "devbox/%9", STATE_IDLE, LIGHT_GREY),
        (909.0, "devbox/missing", STATE_ACTIVE, LIGHT_GREEN),
    ]
    doc = activity_document(rows, views, now, since=500.0)
    feed = doc["feed"]
    assert [item["ts"] for item in feed] == sorted(
        [item["ts"] for item in feed], reverse=True)
    assert len(feed) == 9
    by_key = {item["key"]: item for item in feed}
    assert "devbox/missing" not in by_key
    assert by_key["devbox/%1"]["label"] == "terminó"
    assert by_key["devbox/%2"]["label"] == "pide permiso"
    assert by_key["devbox/%3"]["label"] == "error al final"
    assert by_key["devbox/%4"]["label"] == "sin cambios hace rato"
    assert by_key["devbox/%5"]["label"] == "proceso terminado"
    assert by_key["devbox/%6"]["label"] == "pasó a trabajando"
    assert by_key["devbox/%7"]["label"] == "pasó a quieto"
    assert by_key["devbox/%8"]["label"] == "pasó a raro"
    assert by_key["devbox/%9"]["label"] == "oculto por privacidad"
    entry = by_key["devbox/%1"]
    assert entry["ago_s"] == 100
    assert entry["host"] == "devbox" and entry["tmux_id"] == "1.0"
    assert entry["window"] == "1 · acme" and entry["light"] == LIGHT_GREY
    assert entry["state"] == STATE_IDLE

    # Since None: only the last 30 minutes.
    recent_rows = [
        (now - 1900.0, "devbox/%1", STATE_IDLE, LIGHT_GREY),
        (now - 1700.0, "devbox/%2", STATE_WAITING, LIGHT_RED),
    ]
    default_doc = activity_document(recent_rows, views, now)
    assert [item["key"] for item in default_doc["feed"]] == ["devbox/%2"]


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
        assert doc["now"][0]["label"] == "Claude trabaja en acme"
        assert doc["feed"][0]["ts"] == 990.0
        assert doc["feed"][0]["label"] == "pasó a trabajando"

        assert activity_payload(service, "since=995", now=1000.0)["feed"] == []
        # Invalid since is ignored.
        assert activity_payload(service, "since=abc", now=1000.0)["feed"]
        assert parse_since("since=nan") is None
        assert parse_since("since=999.5") == 999.5
    finally:
        store.close()
