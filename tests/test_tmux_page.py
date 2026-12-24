"""The static /tmux page and its navigation links."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "hub" / "dashboard" / "static"
TMUX = STATIC / "tmux.html"
PAGES = ("dashboard.html", "analytics.html", "projects.html", "timeline.html",
         "portfolio.html")


def _html() -> str:
    return TMUX.read_text(encoding="utf-8")


def _without_comments(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return text


def test_tmux_page_exists_and_is_self_contained():
    assert TMUX.is_file()
    raw = _html()
    code = _without_comments(raw)
    assert "http://" not in code
    assert "https://" not in code
    assert "<script src" not in code.lower()
    assert "<link" not in code.lower()
    assert "<style>" in raw and "<script>" in raw


def test_tmux_page_has_contract_strings():
    raw = _html()
    for needle in ("/api/tmux", "/api/tmux/pane", "solo lo que requiere atención",
                   "oculto por privacidad"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_has_ui_controls():
    raw = _html()
    for needle in ("auto-fill", "aria-expanded", "last_activity", "location",
                   "detail", "copiar", "Escape", "clipboard"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_shows_tmux_ids_and_window_title_separator():
    raw = _html()
    assert "tmux_id" in raw
    assert " · " in raw
    assert "index + ' · ' + name" in raw


def test_tmux_page_has_pane_categories_and_confidence():
    raw = _html()
    for needle in ("agente", "monitor_sistema", "monitor_flujo", "servidor",
                   "shell_ejecutando", "shell_inactiva", "editor", "ssh",
                   "otro", "confidence", "probable",
                   "mapeo por carpeta y actividad", "ver más", "último evento"):
        assert needle in raw, f"missing {needle!r}"
    assert ".sort(" not in raw


def test_tmux_page_has_live_activity_panel():
    raw = _html()
    for needle in ("/api/tmux/activity", "position: fixed", "En vivo",
                   "Ahora", "Actividad", "scrollIntoView"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_never_assigns_html_with_api_data():
    raw = _html()
    # Only an empty-string reset (innerHTML = '') is allowed.
    leftovers = re.sub(r"\.innerHTML\s*=\s*(['\"])\1\s*;", "", raw)
    assert "innerHTML" not in leftovers


def test_tmux_page_has_two_axis_semaphore_and_counts():
    raw = _html()
    for needle in ("te_necesita", "para_revisar", "te necesitan",
                   "para revisar", "trabajando", "quietos", "has-needs",
                   "window-dots", "win.dots", "reason", "pane-reason"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_has_label_palette_and_actions():
    raw = _html()
    for needle in ("fnv1a", "0x811c9dc5", "16777619", "Math.imul",
                   "labelColor", "LABEL_PALETTE", "label-chip",
                   "marcar todo visto", "marcar visto", "🔕", "🔔",
                   "/api/tmux/seen", "/api/tmux/mute", "mostrar todos",
                   "solo lo que te necesita o está para revisar",
                   "solo en este navegador",
                   "silencia para todos y deja de mandar a Qwen",
                   "mute_key", "muted", "needs", "review"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_palette_avoids_semaphore_colours():
    raw = _html()
    for color in ("#0277BD", "#5C6BC0", "#7E57C2", "#AB47BC",
                  "#D81B60", "#EC407A", "#29B6F6", "#00ACC1",
                  "#4DB6AC", "#8D6E63", "#657633", "#64748B"):
        assert color in raw, f"missing palette colour {color}"
    for old in ("#C62828", "#D58534", "#CBCB2A", "#7ACB2A",
                "#2ACB2A", "#2ACB7A", "#2ACBCB"):
        assert old not in raw, f"old semaphore colour still present: {old}"


def test_tmux_page_has_workspace_and_title_favicon():
    raw = _html()
    for needle in ("localStorage", "LIVE_FILTERS_KEY", "MAIN_FILTERS_KEY",
                   "Content-Type", "application/json", "method: 'POST'",
                   "document.title", "Terminales", "canvas",
                   "toDataURL", "getContext('2d')", "rel = 'icon'"):
        assert needle in raw, f"missing {needle!r}"
    assert ".sort(" not in raw


def test_existing_pages_link_to_tmux():
    for name in PAGES:
        page = (STATIC / name).read_text(encoding="utf-8")
        assert 'href="/tmux"' in page, f"{name} lacks the Tmux nav link"

def test_tmux_page_project_labels_are_soft_and_readable():
    raw = _html()
    assert "applyLabelStyle" in raw
    assert "hexToRgba(colors.bg, 0.16)" in raw
    assert "hexToRgba(colors.bg, 0.55)" in raw
    assert "node.style.color = '#D4D4D8'" in raw
    assert "chip.style.backgroundColor = colors.bg" not in raw
    assert "chip.style.color = colors.fg" not in raw
    block = re.search(r"var LABEL_PALETTE = \[(.*?)\];", raw, re.S)
    assert block
    colors = re.findall(r"bg: '(#[0-9A-Fa-f]{6})'", block.group(1))
    assert len(colors) == 12

    def rgb(value):
        value = value.lstrip("#")
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))

    def blend(fg, bg, alpha):
        return tuple(round(alpha * f + (1 - alpha) * b)
                     for f, b in zip(rgb(fg), rgb(bg)))

    def luminance(rgb_value):
        values = [c / 255 for c in rgb_value]
        linear = [c / 12.92 if c <= 0.04045
                  else ((c + 0.055) / 1.055) ** 2.4 for c in values]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    def contrast(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    text = rgb("#D4D4D8")
    for color in colors:
        for surface in ("#14141A", "#1E1E24", "#0C0C0E"):
            assert contrast(text, blend(color, surface, 0.16)) >= 4.5


def test_tmux_page_live_panel_is_resizable_with_pointer_events():
    raw = _html()
    for needle in ("side-resizer", "pointerdown", "pointermove", "pointerup",
                   "pointercancel", "col-resize", "touch-action: none",
                   "SIDE_DEFAULT_WIDTH = 320", "SIDE_MIN_WIDTH = 220",
                   "SIDE_MAX_FRACTION = 0.5", "SIDE_WIDTH_KEY",
                   "onResizerDblClick", "dblclick", "isNarrowScreen",
                   "--side-width", "setPointerCapture"):
        assert needle in raw, f"missing {needle!r}"
    assert "chip.style.backgroundColor" not in raw


def test_tmux_page_window_headers_keep_tmux_number_and_name():
    raw = _html()
    title = re.search(r"function windowTitleText\(win\) \{(.*?)\n  \}", raw, re.S)
    assert title
    assert "legacyWindowTitle(index, name)" in title.group(1)
    assert "var name = windowLabelOnly(win);" in title.group(1)
    assert "function legacyWindowTitle(index, name)" in raw
    assert "index + ' · ' + name" in raw
    assert "labelChip(label, 'window-title')" in raw
    assert "renderWindow(win, shown, hostName, sessionName, panes, orderingAvailable)" in raw
    assert "side-entry-where', tmuxId" in raw
    assert "paneTmuxId(pane, entry.win ? entry.win.index : null)" in raw


def test_tmux_page_window_ordering_ui_and_endpoint():
    raw = _html()
    for needle in ("/api/tmux/order", "custom_order", "window-drag-handle",
                   "window-drop-slot", "startWindowDrag", "onWindowHandleKeydown",
                   "ArrowUp", "ArrowDown", "sendSessionOrder", "moveWindowKey",
                   "pinWindowKey", "resetSessionOrder", "volver al orden de tmux",
                   "fijar arriba", "window-move-up", "window-move-down",
                   "window-drop-slot", "dropTargetKey", "dragState",
                   "pendingDragRefresh", "reset: true", "order: newOrder",
                   "pointermove", "pointerup"):
        assert needle in raw, f"missing {needle!r}"
    assert ".sort(" not in raw

def test_tmux_page_history_groups_and_pagination():
    raw = _html()
    for needle in ("hace minutos", "última hora", "hoy", "ayer", "antes",
                   "ACTIVITY_GROUPS", "activityBucket", "sameDay",
                   "activityNowSeconds", "entryAgeSeconds", "mergeActivityFeed",
                   "activityLast", "activityHasMore", "activityLoadingMore",
                   "activityGeneratedAt", "ACTIVITY_LIMIT = 100",
                   "loadMoreActivity", "onSideScroll", "side-panel-body",
                   "/api/tmux/activity' + activityQueryString({",
                   "before: oldest, limit: ACTIVITY_LIMIT",
                   "doc.more", "before: oldest"):
        assert needle in raw, f"missing {needle!r}"
    assert "sin datos" not in raw
    assert "sin actividad" not in raw


def test_tmux_page_never_empty_messages():
    raw = _html()
    for needle in ("noMovementMessage", "lastMovementInfo",
                   "'sin movimiento en '", "' min · lo último: '",
                   "todavía no hay historial", "horas", "fmtAge"):
        if needle == "horas":
            continue
        assert needle in raw, f"missing {needle!r}"
    assert "sin movimiento en X min · lo último:" in raw or         "sin movimiento en ' + x + ' min · lo último: " in raw
    assert "todavía no hay historial" in raw


def test_tmux_page_feed_kinds_and_typing():
    raw = _html()
    for needle in ("side-entry-frase", "side-entry-escribiendo", "kind",
                   "✍️ tú escribiendo", "✍️ escribiendo", "chip-typing",
                   "entryIsTyping", "typingChip", "pane.typing === true",
                   "typing.push", "typing.concat(rest)",
                   "opacity: .82"):
        assert needle in raw, f"missing {needle!r}"

def test_tmux_page_live_filters_are_sent_to_activity_endpoint():
    raw = _html()
    for needle in ("activityFilterQuery", "activityQueryString",
                   "hide_cats=", "hide_labels=", "only_label=",
                   "attention=1", "kinds=",
                   "var kinds = ['estado', 'frase', 'escribiendo'];",
                   "if (liveFilters.indications !== false) kinds.push('indicacion');",
                   "reloadActivity", "activityRequestSeq",
                   "since: activityLastTs",
                   "before: oldest, limit: ACTIVITY_LIMIT"):
        assert needle in raw, f"missing {needle!r}"
    assert raw.count("reloadActivity();") >= 5


def test_tmux_page_attention_empty_messages_and_resolution():
    raw = _html()
    for needle in ("lastAttentionInfo", "attentionEmptyMessage",
                   "activityLastAttention", "last_attention",
                   "'nada te necesita ahora · lo último que te necesitó: '",
                   "'nada te necesitó todavía'",
                   "sideEntryIsResolution",
                   "text === 'visto' || text === 'resuelto'",
                   "kind === 'indicacion' || kind === 'frase' || kind === 'escribiendo'"):
        assert needle in raw, f"missing {needle!r}"
    assert raw.count("attentionEmptyMessage()") >= 3


def test_tmux_page_indications_filter_chip_and_style():
    raw = _html()
    for needle in ("filter-indications", "'indicaciones'",
                   "indications: true",
                   "typeof parsed.indications === 'boolean'",
                   "liveFilters.indications === false",
                   "side-entry-indicacion", "kind === 'indicacion'",
                   "📨 recibió indicación"):
        assert needle in raw, f"missing {needle!r}"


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


def test_tmux_page_popover_marks_review_pane_seen_on_open():
    raw = _html()
    body = _js_function(raw, "openPane")
    assert "paneAttention(pane) === 'para_revisar'" in body
    assert "postJson('/api/tmux/seen', { keys: [key] })" in body
    assert body.count("postJson('/api/tmux/seen'") == 1
    assert "refreshNow()" in body
    seen_at = body.index("postJson('/api/tmux/seen'")
    dialog_at = body.index("renderDialog()")
    assert seen_at < dialog_at
    render = _js_function(raw, "renderDialog")
    assert "paneAttention(pane) === 'para_revisar'" in render
    assert render.index("addEventListener('click'") < render.index(
        "postJson('/api/tmux/seen', { keys: [key] })")



def test_tmux_page_has_no_raw_html_sinks():
    raw = _html()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                 "document.write"):
        assert sink not in raw, f"unsafe HTML sink present: {sink!r}"
    el_body = _js_function(raw, "el")
    assert "node.textContent = String(text)" in el_body
    link_body = _js_function(raw, "agentLinkNode")
    assert "safeUrl" in link_body


def test_tmux_page_host_filter_chips_and_project_host_abbrev():
    raw = _html()
    for needle in ("filter-hosts", "filter-host", "hostAbbrev",
                   "hostAbbrevBadge", "hosts.length", "onlyHost",
                   "hiddenHosts", "applyHostsMain",
                   "aplicar también a la vista principal",
                   "mostrar todas", "filter-host-reset", "filter-host-name",
                   "hide_hosts=", "only_host=", "side-entry-host",
                   "hostVisibleForMain", "labelToken",
                   "hiddenLabelMatches", "onlyLabelMatches",
                   "projectLabelsByHost", "filter-projects",
                   "projRow.dataset.host = group.host",
                   "labelToken(group.host, label)",
                   "hostAbbrevBadge(entryHost, 'side-entry-host')",
                   "hostAbbrevBadge(hostName, 'filter-host-tag')"):
        assert needle in raw, f"missing {needle!r}"
    abbrev = _js_function(raw, "hostAbbrev")
    assert "slice(0, 4)" in abbrev
    host_row_at = raw.index("filter-hosts")
    cat_row_at = raw.index("var catRow = el('div', 'filter-row')")
    proj_at = raw.index("projectLabelsByHost().forEach")
    assert host_row_at < cat_row_at < proj_at


def test_tmux_page_live_panel_layout_respects_side_panel_at_1023():
    raw = _html()
    assert "@media (max-width: 1023px)" in raw
    assert "max-width: 899px" not in raw
    assert "matchMedia('(max-width: 1023px)')" in raw
    assert "nav, header, .toolbar, .server-error, .legend, .category-filters { margin-right: var(--side-width); transition: margin-right .15s ease; }" in raw
    assert "body.side-collapsed .category-filters { margin-right: 28px; }" in raw
    assert "main { margin-right: 0; }" not in raw  # the media query resets every block


def test_tmux_page_live_filters_collapsible_and_windows_on_demand():
    raw = _html()
    for needle in ("LIVE_FILTERS_OPEN_KEY = 'tmux:live-filters-open'",
                   "var liveFiltersOpen = false;", "var liveWindowsOpen = false;",
                   "loadLiveFiltersOpen", "saveLiveFiltersOpen",
                   "countActiveLiveFilters", "DEFAULT_LIVE_HIDDEN_CATS",
                   "Filtros (' + activeCount + ' activos)",
                   "windowFilterLabelCount", " ventanas (' + windowCount + ')",
                   "side-filters-toggle", "side-filters-body",
                   "filter-windows-body"):
        assert needle in raw, f"missing {needle!r}"
    assert "'▸' : '▾'" in raw or "(liveFiltersOpen ? '▾' : '▸')" in raw


def test_tmux_page_card_provider_changed_and_state_age():
    raw = _html()
    for needle in ("agentProviderLabel", "paneChangedText",
                   "sin cambios hace ≥ ", "paneStateAgeChip",
                   "paneStateLabel", "chip-state-age", "agesCoincide",
                   "rojo", "para revisar", "trabajando", "quieto"):
        assert needle in raw, f"missing {needle!r}"
    provider = _js_function(raw, "agentProviderLabel")
    assert "ag.provider" in provider and "pane.provider" in provider
    assert "pane.command" in provider and r"/^\d+(\.\d+)+$/" in provider
    assert "return 'agente'" in provider
    agent = _js_function(raw, "renderAgentPane")
    assert "agentProviderLabel(pane)" in agent
    assert "paneStateAgeChip(pane)" in agent
    assert "paneChangedText(pane)" in agent
    assert "cambió hace ' + fmtAge(pane.changed_ago_s)" not in raw
    inline = _js_function(raw, "renderInlinePane")
    assert "paneStateAgeChip(pane)" in inline
    medium = _js_function(raw, "renderMediumPane")
    assert "paneStateAgeChip(pane)" in medium
    minimal = _js_function(raw, "renderMinimalPane")
    assert "paneStateAgeChip(pane)" in minimal


def test_tmux_page_popover_single_motive_row():
    raw = _html()
    assert "'Motivos'" not in raw
    assert raw.count("addSignalRow(sigSec, 'Motivo'") == 1
    dialog = _js_function(raw, "renderDialog")
    assert "motivoNode" in dialog
    assert "'Motivo'" in dialog
    assert "'Sin cambios'" in dialog
    assert "'hace ' + fmtAge(pane.changed_ago_s)" not in dialog


def test_tmux_page_saved_filters_mute_and_order_keys_are_host_scoped():
    raw = _html()
    for needle in ("'tmux:sess:' + hostName + '/' + sessionName",
                   "'tmux:host:' + hostName",
                   "String(hostName || '') + ':' + String(sessionName || '') + ':' + name",
                   "liveFilters.hiddenLabels.push(token)",
                   "liveFilters.onlyLabel = liveFilters.onlyLabel === token ? '' : token"):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_has_view_controls_for_columns_and_density():
    raw = _html()
    for needle in (
        'class="view-controls" id="view-controls"',
        'id="columns-control"', 'id="density-control"',
        "Columnas:", "Densidad:",
        'data-columns="auto"', 'data-columns="1"', 'data-columns="2"',
        'data-columns="3"', 'data-columns="4"', 'data-columns="5"',
        'data-density="comoda"', 'data-density="compacta"', 'data-density="minima"',
        "cómoda", "compacta", "mínima",
        "tmux:columns:desktop", "tmux:columns:mobile", "tmux:density",
        "document.body.dataset.density", "document.body.dataset.columns",
        "target.closest('.view-control-btn[data-columns]')",
        "target.closest('.view-control-btn[data-density]')",
        'body[data-columns="1"] .windows',
        'body[data-columns="5"] .windows',
        "repeat(1, minmax(0, 1fr))", "repeat(5, minmax(0, 1fr))",
    ):
        assert needle in raw, f"missing {needle!r}"
    assert raw.index('class="toolbar"') < raw.index('id="view-controls"')
    assert raw.index('id="view-controls"') < raw.index('<main id="hosts">')


def test_tmux_page_compact_and_minimal_renderers():
    raw = _html()
    for needle in (
        "function isQuietPane(", "function renderPaneCompact(",
        "function renderWindowCompact(", "function renderWindowMinima(",
        "function compactPaneProvider(", "function compactPanePhraseText(",
        "function compactPaneAge(", "function compactSummaryLine(",
        "function createWindowCard(", "function buildWindowHead(",
        "quiet-toggle", "quietos", "▸ ", "▾ ",
        "min-pane-dot", "window-dots-min", "window-min-meta",
        "window-summary-line", "aria-expanded", "pane-compact",
        "if (density === 'compacta')", "if (density === 'minima')",
    ):
        assert needle in raw, f"missing {needle!r}"


def test_tmux_page_default_density_is_comoda_and_base_grid_kept():
    raw = _html()
    assert "var density = 'comoda';" in raw
    assert ".windows { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }" in raw
    assert 'body[data-columns="auto"] .windows' not in raw


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_tmux_page_view_pref_and_compact_helpers():
    raw = _html()
    fns = "\n".join(_js_function(raw, name) for name in (
        "normalizeDensity", "normalizeColumns", "isMobileColumnsWidth",
        "currentColumnsValue", "compactPanePhraseText", "panePhraseText",
    ))
    script = f"""
var window = {{ innerWidth: 1200 }};
var document = {{ documentElement: {{ clientWidth: 1200 }} }};
var DENSITIES = ['comoda', 'compacta', 'minima'];
var COLUMNS_DESKTOP = ['auto', '1', '2', '3', '4', '5'];
var COLUMNS_MOBILE = ['auto', '1', '2'];
var COLUMNS_MOBILE_MAX = 600;
var columnsDesktop = '3';
var columnsMobile = '2';
{fns}
console.log(JSON.stringify([
  normalizeDensity('compacta'), normalizeDensity('nope'),
  normalizeColumns('5', false), normalizeColumns('5', true),
  isMobileColumnsWidth(), currentColumnsValue(),
  compactPanePhraseText({{ phrase: 'uno dos tres cuatro cinco seis siete' }}, false),
  compactPanePhraseText({{ phrase: 'corto' }}, false),
  compactPanePhraseText({{ private: true, phrase: 'secreto' }}, true)
]));
window.innerWidth = 390;
document.documentElement.clientWidth = 390;
console.log(JSON.stringify([isMobileColumnsWidth(), currentColumnsValue()]));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         timeout=30, check=True).stdout
    first, second = [json.loads(line) for line in out.strip().splitlines()]
    assert first == [
        "compacta", "comoda", "5", "auto", False, "3",
        "uno dos tres cuatro cinco seis…", "corto", "oculto por privacidad",
    ]
    assert second == [True, "2"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_tmux_page_quiet_pane_folding_helpers():
    raw = _html()
    fns = "\n".join(_js_function(raw, name) for name in (
        "normalizeLight", "isAttention", "paneAttention", "paneNeedsAttention",
        "isQuietPane",
    ))
    script = f"""
var LIGHT_LABELS = {{ rojo: 'rojo', ambar: 'ámbar', verde: 'verde', gris: 'gris' }};
{fns}
console.log(JSON.stringify([
  isQuietPane({{ light: 'gris' }}),
  isQuietPane({{ light: 'rojo' }}),
  isQuietPane({{ light: 'ambar' }}),
  isQuietPane({{ light: 'verde' }}),
  isQuietPane({{ light: 'gris', attention: 'te_necesita' }}),
  isQuietPane({{ light: 'gris', attention: 'nada' }})
]));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         timeout=30, check=True).stdout
    assert json.loads(out) == [True, False, False, False, False, True]
