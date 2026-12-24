"""Integration QA for the /tmux page: density-aware filters, poll state, drag."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "hub" / "dashboard" / "static"
TMUX = STATIC / "tmux.html"
NODE = shutil.which("node")


def _html() -> str:
    return TMUX.read_text(encoding="utf-8")


def _js_function(raw: str, name: str) -> str:
    start = raw.index("function " + name + "(")
    opening = raw.index("{", start)
    depth = 0
    for idx in range(opening, len(raw)):
        if raw[idx] == "{":
            depth += 1
        elif raw[idx] == "}":
            depth -= 1
            if depth == 0:
                return raw[start:idx + 1]
    raise AssertionError(f"unterminated function {name}")


def test_tmux_page_minima_dots_follow_filtered_panes():
    raw = _html()
    body = _js_function(raw, "renderWindowMinima")
    assert "panes.map(function (pane) { return normalizeLight(pane && pane.light); })" in body
    assert "var pane = panes[idx];" in body
    assert "fullPanes[idx]" not in body


def test_tmux_page_compact_search_unfolds_quiet_panes():
    raw = _html()
    body = _js_function(raw, "renderWindowCompact")
    assert "var searchActive = searchNeedle() !== '';" in body
    assert "if (!searchActive && isQuietPane(pane)) quietPanes.push(pane);" in body


def test_tmux_page_keyboard_skips_muted_and_reaches_quiet_panes():
    raw = _html()
    nav = _js_function(raw, "navigateAttentionPane")
    assert ".closest('.window-card.muted')" in nav
    focus = _js_function(raw, "focusPaneFromActivity")
    assert "density === 'compacta' && isQuietPane(info.pane)" in focus
    assert "quietExpanded[quietKey] = true;" in focus
    entry = _js_function(raw, "findPaneEntry")
    assert "host: hosts[i]" in entry
    assert "session: sessions[j]" in entry


def test_tmux_page_poll_preserves_focus_scroll_and_dialog_state():
    raw = _html()
    assert "function captureHostsFocus()" in raw
    assert "function restoreHostsFocus(desc)" in raw
    focus = _js_function(raw, "captureHostsFocus")
    for needle in ("type: 'pane'", "type: 'accordion'", "type: 'quiet'",
                   "type: 'handle'", "type: 'id'"):
        assert needle in focus
    rerender = _js_function(raw, "rerender")
    assert "var focusDesc = captureHostsFocus();" in rerender
    assert "var sideScroll = sideBody ? sideBody.scrollTop : null;" in rerender
    assert "sideBody.scrollTop = sideScroll;" in rerender
    assert "restoreHostsFocus(focusDesc);" in rerender
    dialog = _js_function(raw, "renderDialog")
    assert "var dialogScroll = dialogEl.scrollTop;" in dialog
    assert "dialogEl.scrollTop = dialogScroll;" in dialog
    assert "var feedGroupExpanded = {};" in raw
    group = _js_function(raw, "renderFeedGroup")
    assert "feedGroupExpanded[groupId] === true" in group
    assert "feedGroupExpanded[groupId] = expand;" in group


def test_tmux_page_drag_uses_original_rects_for_drop_target():
    raw = _html()
    assert "function pickDropTarget(rects, clientX, clientY)" in raw
    assert "pickDropTarget(dragState.rects, clientX, clientY)" in raw
    start = _js_function(raw, "startWindowDrag")
    assert "var rects = [];" in start
    assert "rects: rects," in start


@pytest.mark.skipif(not NODE, reason="node is not available")
def test_pick_drop_target_rectangles(tmp_path):
    raw = _html()
    fn = _js_function(raw, "pickDropTarget")
    rects = [
        {"card": "a", "key": "devbox/%1", "left": 0, "top": 0, "width": 100, "height": 50},
        {"card": "b", "key": "devbox/%2", "left": 100, "top": 0, "width": 100, "height": 50},
    ]
    script = tmp_path / "run.js"
    script.write_text(
        "var rects = " + json.dumps(rects) + ";\n" + fn + "\n"
        "var out = [\n"
        "  pickDropTarget(rects, 20, 10),\n"
        "  pickDropTarget(rects, 80, 10),\n"
        "  pickDropTarget(rects, 120, 10),\n"
        "  pickDropTarget(rects, 190, 10),\n"
        "  pickDropTarget(rects, 250, 10),\n"
        "  pickDropTarget(null, 1, 1)\n"
        "];\n"
        "process.stdout.write(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    result = subprocess.run([NODE, str(script)], check=True, capture_output=True, text=True)
    out = json.loads(result.stdout)
    assert [(entry["item"]["key"], entry["before"]) if entry else None for entry in out[:4]] == [
        ("devbox/%1", True),
        ("devbox/%1", False),
        ("devbox/%2", True),
        ("devbox/%2", False),
    ]
    assert out[4] is None
    assert out[5] is None
