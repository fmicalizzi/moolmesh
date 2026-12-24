"""E13 W3 behavior in the static /tmux page: activity, keyboard, search, deep links."""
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


def test_tmux_page_phrases_filter_chip_defaults_on():
    raw = _html()
    for needle in (
        "phrases: true",
        "liveFilters.phrases = typeof parsed.phrases === 'boolean' ? parsed.phrases : true;",
        "filter-phrases",
        "'frases'",
        "liveFilters.phrases === false && kind === 'frase'",
        "kinds = kinds.filter(function (kind) { return kind !== 'frase'; });",
        "liveFilters.phrases = liveFilters.phrases === false;",
    ):
        assert needle in raw, f"missing {needle!r}"


def test_group_feed_entries_is_self_contained_pure_function():
    raw = _html()
    body = _js_function(raw, "groupFeedEntries")
    assert "window." not in body
    assert "document." not in body
    assert "localStorage" not in body
    assert "FEED_GROUP_WINDOW_S" not in body
    assert "groupFeedEntries(visible, FEED_GROUP_WINDOW_S)" in raw


@pytest.mark.skipif(not NODE, reason="node is not available")
def test_group_feed_entries_alternating_states(tmp_path):
    raw = _html()
    fn = _js_function(raw, "groupFeedEntries")
    entries = [
        {"kind": "estado", "key": "devbox/%2", "state": "QUIETO", "light": "gris",
         "text": "terminó", "ts": 1000, "host": "devbox", "tmux_id": "1.1",
         "label": "widget-services"},
        {"kind": "estado", "key": "devbox/%2", "state": "ACTIVO", "light": "verde",
         "text": "empezó a trabajar", "ts": 900, "host": "devbox", "tmux_id": "1.1",
         "label": "widget-services"},
        {"kind": "estado", "key": "devbox/%2", "state": "QUIETO", "light": "gris",
         "text": "terminó", "ts": 800, "host": "devbox", "tmux_id": "1.1",
         "label": "widget-services"},
        {"kind": "estado", "key": "devbox/%2", "state": "ACTIVO", "light": "verde",
         "text": "empezó a trabajar", "ts": 700, "host": "devbox", "tmux_id": "1.1",
         "label": "widget-services"},
    ]
    script = tmp_path / "run.js"
    script.write_text(
        fn + "\nvar out = groupFeedEntries(" + json.dumps(entries) + ", 600);\n"
        "process.stdout.write(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    result = subprocess.run([NODE, str(script)], check=True, capture_output=True, text=True)
    out = json.loads(result.stdout)
    assert len(out) == 1
    group = out[0]
    assert group["grouped"] is True
    assert group["groupCount"] == 4
    assert len(group["entries"]) == 4
    assert group["text"] == "trabajando ↔ quieto ×4 en 10 min"
    assert group["ts"] == 1000
    assert group["key"] == "devbox/%2"


@pytest.mark.skipif(not NODE, reason="node is not available")
def test_group_feed_entries_window_and_breaks(tmp_path):
    raw = _html()
    fn = _js_function(raw, "groupFeedEntries")
    entries = [
        {"kind": "estado", "key": "devbox/%2", "state": "ACTIVO", "ts": 4000},
        {"kind": "estado", "key": "devbox/%2", "state": "QUIETO", "ts": 3900},
        {"kind": "estado", "key": "devbox/%2", "state": "ACTIVO", "ts": 3800},
        {"kind": "estado", "key": "devbox/%2", "state": "QUIETO", "ts": 3000},
        {"kind": "frase", "key": "devbox/%2", "text": "hola", "ts": 2900},
        {"kind": "estado", "key": "devbox/%2", "state": "ACTIVO", "ts": 2800},
        {"kind": "estado", "key": "devbox/%3", "state": "QUIETO", "ts": 2700},
    ]
    script = tmp_path / "run.js"
    script.write_text(
        fn + "\nvar out = groupFeedEntries(" + json.dumps(entries) + ", 600);\n"
        "process.stdout.write(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    result = subprocess.run([NODE, str(script)], check=True, capture_output=True, text=True)
    out = json.loads(result.stdout)
    assert out[0]["grouped"] is True
    assert out[0]["groupCount"] == 3
    assert out[0]["text"] == "trabajando ↔ quieto ×3 en 10 min"
    assert out[1]["ts"] == 3000
    assert "grouped" not in out[1]
    assert out[2]["kind"] == "frase"
    assert out[3]["ts"] == 2800
    assert out[4]["ts"] == 2700


def test_tmux_page_feed_groups_expand_on_click():
    raw = _html()
    for needle in (
        "function renderFeedGroup(entry)",
        "function renderFeedItem(entry)",
        "side-feed-grouped-children",
        "aria-expanded",
        "children.hidden = !children.hidden",
        "renderFeedItem(entry)",
    ):
        assert needle in raw, f"missing {needle!r}"
    assert "groupFeedEntries(visible, FEED_GROUP_WINDOW_S)" in raw


def test_tmux_page_keyboard_shortcuts_and_help():
    raw = _html()
    for needle in (
        "function onGlobalKeydown(ev)",
        "isTypingTarget(ev.target)",
        "tag === 'input' || tag === 'textarea' || tag === 'select'",
        "ev.ctrlKey || ev.metaKey || ev.altKey",
        "function navigateAttentionPane(light, direction)",
        "navigateAttentionPane('rojo', 1)",
        "navigateAttentionPane('rojo', -1)",
        "navigateAttentionPane('ambar', 1)",
        "function focusSearchInput()",
        "function applyMachineShortcut(digit)",
        "liveFilters.applyHostsMain = true",
        "setOnlyAttention(!onlyAttention)",
        "function markFocusedPaneSeen()",
        "postJson('/api/tmux/seen', { keys: [key] })",
        "function openHelpDialog()",
        "Atajos de teclado",
        "id=\"help-backdrop\"",
        "key === 'Escape' || key === '?'",
        "active.classList.contains('pane')",
        "row.setAttribute('tabindex', '0')",
        ".pane:focus-visible",
        "scrollIntoView",
        "pane-flash",
        "document.addEventListener('keydown', onGlobalKeydown)",
    ):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_search_input_and_client_filtering():
    raw = _html()
    for needle in (
        '<input type="search" id="tmux-search" placeholder="buscar (/)">',
        "tmux-search-count",
        "function normalizeSearchText(text)",
        "normalize('NFD')",
        "function paneMatchesSearch(pane, win)",
        "function updateSearchCount()",
        "coincidencias",
        "paneMatchesSearch(p, win)",
        "searchInput.addEventListener('input', onSearchInput)",
        "searchQuery = input ? String(input.value || '') : '';",
        "if (!paneMatchesSearch(p, win)) return;",
        "node.hidden = !active;",
    ):
        assert needle in raw, f"missing {needle!r}"
    assert "localStorage.setItem('tmux:search" not in raw
    assert "localStorage.getItem('tmux:search" not in raw


def test_tmux_page_deep_links_and_panel_entry_hrefs():
    raw = _html()
    for needle in (
        "function hashPaneKey()",
        "function setPaneHash(key)",
        "function clearPaneHash()",
        "function syncDialogFromHash()",
        "function openPendingHashPane()",
        "window.history.replaceState(null, '', '#pane=' + encodeURIComponent(String(key)))",
        "window.addEventListener('hashchange', syncDialogFromHash)",
        "syncDialogFromHash();",
        "openPendingHashPane();",
        "btn.setAttribute('href', '#pane=' + encodeURIComponent(entryKey))",
        "var btn = el(entryKey ? 'a' : 'button', cls);",
        "closeDialog();",
    ):
        assert needle in raw, f"missing {needle!r}"


@pytest.mark.skipif(not NODE, reason="node is not available")
def test_tmux_page_script_passes_node_check(tmp_path):
    raw = _html()
    start = raw.index("<script>") + len("<script>")
    end = raw.index("</script>", start)
    script = tmp_path / "tmux.js"
    script.write_text(raw[start:end], encoding="utf-8")
    result = subprocess.run([NODE, "--check", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
