"""The static /tmux page and its navigation links."""
import re
from pathlib import Path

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
