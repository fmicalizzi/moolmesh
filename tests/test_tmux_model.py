"""hub.tmux.model: lights, merge rule and the /api/tmux document."""
import json
import subprocess
import sys
from pathlib import Path

from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED, HostStatus,
                            PaneRaw, PaneView, Phrase, Signals, api_document, merge_light,
                            severity, worst)

FIXTURES = Path(__file__).parent / "fixtures" / "tmux"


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
    views = [PaneView(_raw("%1"), Signals("ACTIVO", LIGHT_GREEN, content_hash="h1"),
                      Phrase("ok", LIGHT_RED, generated_at=90, content_hash="h1")),
             PaneView(_raw("%2"), Signals("QUIETO", LIGHT_GREY)),
             PaneView(_raw("%3", 1, "@2"), Signals("QUIETO", LIGHT_GREY))]
    doc = api_document([HostStatus("devbox", True), HostStatus("far", False, "sin conexión")],
                       views, {"devbox/lab/@1": Phrase("resumen", generated_at=95)}, {}, 100.0)
    assert doc["version"] == 1
    assert doc["counts"] == {"rojo": 1, "ambar": 0, "verde": 0, "gris": 2}
    wins = doc["hosts"][0]["sessions"][0]["windows"]
    assert [w["light"] for w in wins] == [LIGHT_RED, LIGHT_GREY]
    assert wins[0]["summary"] == "resumen" and wins[0]["summary_age_s"] == 5
    assert wins[0]["panes"][0]["phrase_age_s"] == 10
    assert doc["hosts"][1]["sessions"] == [] and doc["hosts"][1]["status"] == "sin conexión"
    # The raw screen never reaches the document.
    assert "secret screen" not in json.dumps(doc)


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


def test_llm_light_only_counts_for_the_screen_it_described():
    from hub.tmux.model import PaneView, Phrase, Signals
    sig = Signals(state="ACTIVO", light="verde", reasons=[], content_hash="new",
                  changed_at=0.0)
    stale = Phrase(text="x", light="rojo", generated_at=0.0, content_hash="old")
    assert PaneView(raw=None, signals=sig, phrase=stale).light == "verde"
    fresh = Phrase(text="x", light="ambar", generated_at=0.0, content_hash="new")
    assert PaneView(raw=None, signals=sig, phrase=fresh).light == "ambar"
    unhashed = Phrase(text="x", light="rojo", generated_at=0.0, content_hash="")
    assert PaneView(raw=None, signals=sig, phrase=unhashed).light == "verde"
