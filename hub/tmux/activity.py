"""Live activity data for the tmux observer.

Pure functions over history rows and current pane views: no tmux calls, no
LLM calls and no screen text. The only text shown is the already redacted
phrase (or its first words) and fixed labels.
"""
from __future__ import annotations

from typing import Any

from hub.config import masked_label
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR,
                            STATE_IDLE, STATE_STUCK, STATE_WAITING, PaneView)
from hub.tmux.redact import redact

NOW_ACTIVE_S = 60
NOW_MAX = 12
FEED_WINDOW_S = 30 * 60
FEED_MAX = 60
LABEL_WORDS = 6
PRIVATE_LABEL = "oculto por privacidad"

_TRANSITION_LABELS = {
    STATE_ACTIVE: "pasó a trabajando",
    STATE_WAITING: "pide permiso",
    STATE_ERROR: "error al final",
    STATE_STUCK: "sin cambios hace rato",
    STATE_DEAD: "proceso terminado",
}


def _age_s(now: float, then: float | None) -> int | None:
    if not then:
        return None
    return int(max(0.0, float(now) - float(then)))


def _tmux_id(view: PaneView) -> str:
    return f"{view.raw.window_index}.{view.raw.pane_index}"


def _window_name(view: PaneView, hide_project_names: bool) -> str:
    name = str(view.raw.window_name or "")
    if hide_project_names:
        return masked_label(name, True)
    return name


def _window_label(view: PaneView, hide_project_names: bool = False) -> str:
    return f"{view.raw.window_index} · {_window_name(view, hide_project_names)}"


def _mute_key(view: PaneView) -> str:
    return f"{view.raw.host}:{view.raw.session}:{view.raw.window_name}"


def _entry_label(view: PaneView, hide_project_names: bool = False) -> str:
    if view.signals.private:
        return PRIVATE_LABEL
    return _window_name(view, hide_project_names)


def _entry_category(view: PaneView) -> str:
    return str(getattr(view.signals, "category", "") or "")


def _view_text(view: PaneView) -> str:
    sig = view.signals
    if sig.private:
        return PRIVATE_LABEL
    phrase = view.phrase
    text = redact(phrase.text) if phrase is not None and phrase.text else ""
    words = str(text).split()
    if words:
        return " ".join(words[:LABEL_WORDS])
    return str(view.raw.command or "")


def _feed_fallback(view: PaneView, state: str, prev_state: str | None) -> str:
    if view.signals.private:
        return PRIVATE_LABEL
    if state in _TRANSITION_LABELS:
        return _TRANSITION_LABELS[state]
    if prev_state == STATE_ACTIVE and state == STATE_IDLE:
        return "terminó"
    return f"pasó a {state.lower()}"


def _feed_text(view: PaneView, state: str, prev_state: str | None,
               light: str, prev_light: str | None) -> str:
    if view.signals.private:
        return PRIVATE_LABEL
    if light == LIGHT_GREEN:
        return "empezó a trabajar"
    if prev_light == LIGHT_GREEN and light == LIGHT_AMBER:
        return "terminó"
    if light == LIGHT_RED:
        return "te necesita"
    if prev_light == LIGHT_AMBER and light == LIGHT_GREY:
        return "visto"
    return _feed_fallback(view, state, prev_state)


def activity_document(history_rows: list[tuple[float, str, str, str]],
                      views: list[PaneView], now: float,
                      since: float | None = None,
                      muted: set[str] | None = None,
                      hide_project_names: bool = False) -> dict[str, Any]:
    """Build the ``/api/tmux/activity`` document.

    ``now`` lists panes that are ACTIVO or changed less than 60 seconds ago,
    sorted by age ascending, up to 12. ``feed`` lists history rows with
    ``ts > since`` (last 30 minutes when ``since`` is None) for panes that
    still exist in ``views``, newest first, up to 60. ``muted`` excludes
    entries whose window is muted (``host:session:window_name``). Each entry
    carries the window's ``label`` and ``category`` for the UI filters.
    ``hide_project_names`` masks ``label`` and ``window`` with
    ``masked_label(window_name, True)`` (the API's usual alias).
    """
    now = float(now)
    muted_set = set(muted or ())
    views_by_key: dict[str, PaneView] = {}
    now_items: list[dict[str, Any]] = []
    for view in views:
        key = view.raw.key
        views_by_key[key] = view
        if _mute_key(view) in muted_set:
            continue
        sig = view.signals
        changed_ago_s = _age_s(now, sig.changed_at)
        if sig.state != STATE_ACTIVE and not (
                changed_ago_s is not None and changed_ago_s < NOW_ACTIVE_S):
            continue
        now_items.append({
            "key": key,
            "host": view.raw.host,
            "tmux_id": _tmux_id(view),
            "window": _window_label(view, hide_project_names),
            "label": _entry_label(view, hide_project_names),
            "category": _entry_category(view),
            "light": view.light,
            "state": sig.state,
            "changed_ago_s": changed_ago_s,
            "text": _view_text(view),
        })
    now_items.sort(key=lambda item: (
        item["changed_ago_s"] is None,
        item["changed_ago_s"] if item["changed_ago_s"] is not None else 0))
    now_items = now_items[:NOW_MAX]

    prev_state: dict[str, str] = {}
    prev_light: dict[str, str] = {}
    enriched: list[tuple[float, str, str, str, str | None, str | None, int]] = []
    for index, row in enumerate(history_rows):
        ts, key, state, light = row
        key, state, light = str(key), str(state), str(light)
        enriched.append((
            float(ts), key, state, light,
            prev_state.get(key), prev_light.get(key), index,
        ))
        prev_state[key] = state
        prev_light[key] = light

    cutoff = now - FEED_WINDOW_S if since is None else float(since)
    selected = [
        item for item in enriched
        if item[0] > cutoff and item[1] in views_by_key
        and _mute_key(views_by_key[item[1]]) not in muted_set
    ]
    selected.sort(key=lambda item: (item[0], item[6]), reverse=True)

    feed: list[dict[str, Any]] = []
    for ts, key, state, light, prev_s, prev_l, _index in selected[:FEED_MAX]:
        view = views_by_key[key]
        feed.append({
            "ts": ts,
            "ago_s": int(max(0.0, now - ts)),
            "key": key,
            "host": view.raw.host,
            "tmux_id": _tmux_id(view),
            "window": _window_label(view, hide_project_names),
            "label": _entry_label(view, hide_project_names),
            "category": _entry_category(view),
            "light": light,
            "state": state,
            "text": _feed_text(view, state, prev_s, light, prev_l),
        })

    return {
        "version": 1,
        "generated_at": now,
        "now": now_items,
        "feed": feed,
    }
