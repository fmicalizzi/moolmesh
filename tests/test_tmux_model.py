"""hub.tmux.model: lights, merge rule and the /api/tmux document."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            HostStatus, PaneRaw, PaneView, Phrase, Signals,
                            api_document, merge_light, severity, worst)

FIXTURES = Path(__file__).parent / "fixtures" / "tmux"


def _att(activity="quieto", attention="nada", light=LIGHT_GREY, reason="",
         finished_at=None, seen=False):
    return SimpleNamespace(activity=activity, attention=attention,
                           light=light, reason=reason,
                           finished_at=finished_at,
                           last_activity_at=None, seen=seen)


def _raw(pid="%1", widx=0, wid="@1", host="devbox", top=0, left=0, pidx=None):
    return PaneRaw(host=host, session="lab", window_index=widx, window_name="w", window_id=wid,
                   pane_id=pid, pane_index=int(pid[1:]) if pidx is None else pidx, pid=1,
                   command="bash", path="/tmp", title="", active=True, dead=False,
                   window_activity=0, width=80, height=24, content="secret screen",
                   pane_top=top, pane_left=left)


def test_severity_order_and_worst():
    assert [severity(x) for x in (LIGHT_RED, LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY)] == [0, 1, 2, 3]
    assert severity("nonsense") == 3
    assert worst([LIGHT_GREEN, LIGHT_AMBER, LIGHT_GREY]) == LIGHT_AMBER
    assert worst([]) == LIGHT_GREY


def test_merge_light_never_turns_off_a_programmatic_red():
    assert merge_light(LIGHT_RED, LIGHT_GREEN) == LIGHT_RED
    assert merge_light(LIGHT_GREEN, LIGHT_RED) == LIGHT_RED
    assert merge_light(LIGHT_GREEN, LIGHT_GREY) == LIGHT_GREY      # the LLM may refine
    assert merge_light(LIGHT_AMBER, None) == LIGHT_AMBER
    assert merge_light(LIGHT_GREEN, "purple") == LIGHT_GREEN


def test_api_document_shape_counts_and_window_light():
    views = [
        PaneView(_raw("%1"),
                 Signals("ACTIVO", LIGHT_GREEN, content_hash="h1"),
                 Phrase("ok", LIGHT_RED, generated_at=90, content_hash="h1"),
                 attention=_att("trabajando", "nada", LIGHT_GREEN,
                                "trabajando", None, False)),
        PaneView(_raw("%2"), Signals("QUIETO", LIGHT_GREY),
                 attention=_att("quieto", "nada", LIGHT_GREY, "inactivo")),
        PaneView(_raw("%3", 1, "@2", pidx=0), Signals("QUIETO", LIGHT_GREY),
                 attention=_att("quieto", "te_necesita", LIGHT_RED,
                                "pide permiso", 90.0, False)),
        PaneView(_raw("%4", 1, "@2", pidx=1),
                 Signals("QUIETO", LIGHT_GREY),
                 attention=_att("quieto", "para_revisar", LIGHT_AMBER,
                                "terminó", 80.0, True)),
    ]
    doc = api_document(
        [HostStatus("devbox", True), HostStatus("far", False, "sin conexión")],
        views, {"devbox/lab/@1": Phrase("resumen", generated_at=95)}, {}, 100.0)
    assert doc["version"] == 1
    assert doc["counts"] == {
        "rojo": 1, "ambar": 1, "verde": 1, "gris": 1,
        "te_necesita": 1, "para_revisar": 1, "trabajando": 1, "quietos": 3}
    wins = doc["hosts"][0]["sessions"][0]["windows"]
    assert [w["light"] for w in wins] == [LIGHT_GREEN, LIGHT_AMBER]
    assert [w["activity"] for w in wins] == [LIGHT_GREEN, LIGHT_AMBER]
    assert wins[0]["summary"] == "resumen" and wins[0]["summary_age_s"] == 5
    assert wins[0]["mute_key"] == "devbox:lab:w"
    assert wins[0]["label"] == "w" and wins[0]["muted"] is False
    assert wins[0]["panes"][0]["phrase_age_s"] == 10
    assert wins[0]["panes"][0]["light"] == LIGHT_GREEN
    assert wins[0]["panes"][0]["activity"] == "trabajando"
    assert wins[0]["panes"][0]["attention"] == "nada"
    assert wins[0]["panes"][0]["reason"] == "trabajando"
    assert wins[0]["panes"][0]["seen"] is False
    assert wins[0]["dots"] == [LIGHT_GREEN, LIGHT_GREY]
    second = wins[1]
    assert second["needs"] == 1 and second["review"] == 1
    assert second["dots"] == [LIGHT_RED, LIGHT_AMBER]
    assert second["panes"][0]["finished_ago_s"] == 10
    assert second["panes"][1]["seen"] is True
    assert doc["hosts"][1]["sessions"] == [] and doc["hosts"][1]["status"] == "sin conexión"
    # The raw screen never reaches the document.
    assert "secret screen" not in json.dumps(doc)


def test_api_document_without_attention_is_grey_and_muted_label():
    view = PaneView(_raw("%1"), Signals("ACTIVO", LIGHT_GREEN))
    doc = api_document(
        [HostStatus("devbox", True)], [view], {}, {}, 100.0,
        hide_project_names=True, muted={"devbox:lab:w"})
    pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
    assert pane["light"] == LIGHT_GREY
    assert pane["activity"] == "quieto" and pane["attention"] == "nada"
    assert pane["finished_ago_s"] is None and pane["seen"] is False
    window = doc["hosts"][0]["sessions"][0]["windows"][0]
    assert window["light"] == LIGHT_GREY and window["activity"] == LIGHT_GREY
    assert window["muted"] is True
    assert window["label"].startswith("hidden:") and window["label"] != "w"
    assert doc["counts"]["quietos"] == 1


def test_api_document_exposes_role_label_and_masks_it():
    plain_raw = _raw("%1")
    plain = api_document([HostStatus("devbox", True)],
                         [PaneView(plain_raw, Signals("QUIETO", LIGHT_GREY))],
                         {}, {}, 100.0)
    pane = plain["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
    assert pane["role_label"] == ""

    raw = _raw("%2")
    raw.window_name = "acme"
    raw.role_label = "W1 · acme"
    doc = api_document([HostStatus("devbox", True)],
                       [PaneView(raw, Signals("QUIETO", LIGHT_GREY))],
                       {}, {}, 100.0, hide_project_names=True)
    pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
    assert pane["role_label"].startswith("W1 · hidden:")
    assert "acme" not in pane["role_label"]


def test_api_document_orders_panes_by_tmux_index_and_labels_tmux_id():
    views = [
        PaneView(_raw("%1", widx=1, wid="@1", top=0, left=0, pidx=0), Signals("QUIETO", LIGHT_GREY)),
        PaneView(_raw("%2", widx=1, wid="@1", top=20, left=0, pidx=1), Signals("QUIETO", LIGHT_GREY)),
        PaneView(_raw("%3", widx=1, wid="@1", top=0, left=80, pidx=2), Signals("QUIETO", LIGHT_GREY)),
    ]
    doc = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0)
    panes = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"]
    assert [p["pane_id"] for p in panes] == ["%1", "%2", "%3"]
    assert [p["tmux_id"] for p in panes] == ["1.0", "1.1", "1.2"]
    assert [(p["top"], p["left"]) for p in panes] == [(0, 0), (20, 0), (0, 80)]
    assert [p["index"] for p in panes] == [0, 1, 2]


def test_api_sample_fixture_is_current():
    """api_sample.json is what make_api_sample.py builds from the model."""
    before = (FIXTURES / "api_sample.json").read_text(encoding="utf-8")
    subprocess.run([sys.executable, str(FIXTURES / "make_api_sample.py")], check=True,
                   capture_output=True)
    assert (FIXTURES / "api_sample.json").read_text(encoding="utf-8") == before


def test_api_document_orders_windows_by_saved_order_and_keeps_index():
    raw1 = _raw("%1", widx=0, wid="@0", pidx=0)
    raw1.window_name = "w1"
    raw2 = _raw("%2", widx=1, wid="@1", pidx=0)
    raw2.window_name = "w2"
    raw3 = _raw("%3", widx=2, wid="@2", pidx=0)
    raw3.window_name = "w3"
    raw4 = _raw("%4", widx=1, wid="@1", pidx=1)
    raw4.window_name = "w2"
    views = [
        PaneView(raw1, Signals("QUIETO", LIGHT_GREY), attention=_att()),
        PaneView(raw2, Signals("QUIETO", LIGHT_GREY), attention=_att()),
        PaneView(raw3, Signals("QUIETO", LIGHT_GREY), attention=_att()),
        PaneView(raw4, Signals("QUIETO", LIGHT_GREY), attention=_att()),
    ]
    orders = {"devbox:lab": ["devbox:lab:w3", "devbox:lab:w1",
                             "devbox:lab:missing"]}
    doc = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0,
                       orders=orders)
    session = doc["hosts"][0]["sessions"][0]
    assert session["custom_order"] is True
    wins = session["windows"]
    assert [w["name"] for w in wins] == ["w3", "w1", "w2"]
    assert [w["index"] for w in wins] == [2, 0, 1]
    assert [w["mute_key"] for w in wins] == [
        "devbox:lab:w3", "devbox:lab:w1", "devbox:lab:w2"]
    w2 = wins[2]
    assert [p["pane_id"] for p in w2["panes"]] == ["%2", "%4"]
    assert [p["index"] for p in w2["panes"]] == [0, 1]

    plain = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0)
    session = plain["hosts"][0]["sessions"][0]
    assert session["custom_order"] is False
    assert [w["name"] for w in session["windows"]] == ["w1", "w2", "w3"]
    assert [w["index"] for w in session["windows"]] == [0, 1, 2]

    other = api_document([HostStatus("devbox", True)], views, {}, {}, 100.0,
                         orders={"other:lab": ["other:lab:w3"]})
    assert other["hosts"][0]["sessions"][0]["custom_order"] is False
    assert [w["name"] for w in other["hosts"][0]["sessions"][0]["windows"]] == [
        "w1", "w2", "w3"]


def test_api_document_exposes_provider_state_and_unchanged_age():
    raw = _raw("%1")
    sig = Signals("QUIETO", LIGHT_GREY, provider="claude",
                  changed_at=0.0, unchanged_since=1000.0)
    att = _att("quieto", "nada", LIGHT_GREY, "quieto")
    att.light_changed_at = 1040.0
    doc = api_document([HostStatus("devbox", True)],
                       [PaneView(raw, sig, attention=att)], {}, {}, 1120.0)
    pane = doc["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
    assert pane["provider"] == "claude"
    assert pane["changed_ago_s"] is None
    assert pane["unchanged_since_s"] == 120
    assert pane["state_since_s"] == 80

    plain = api_document([HostStatus("devbox", True)],
                         [PaneView(_raw("%2"), Signals("QUIETO", LIGHT_GREY))],
                         {}, {}, 1120.0)
    pane = plain["hosts"][0]["sessions"][0]["windows"][0]["panes"][0]
    assert pane["provider"] == ""
    assert pane["unchanged_since_s"] is None
    assert pane["state_since_s"] is None


def test_pane_light_comes_from_attention_not_phrase():
    sig = Signals(state="ACTIVO", light="verde", reasons=[], content_hash="new",
                  changed_at=0.0)
    phrase = Phrase(text="x", light="rojo", generated_at=0.0,
                    content_hash="new")
    assert PaneView(raw=None, signals=sig, phrase=phrase).light == LIGHT_GREY
    view = PaneView(raw=None, signals=sig, phrase=phrase,
                    attention=_att(light=LIGHT_AMBER))
    assert view.light == LIGHT_AMBER
