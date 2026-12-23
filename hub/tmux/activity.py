"""Live activity data for the tmux observer.

Pure functions over history rows and current pane views: no tmux calls, no
LLM calls and no screen text. The only text shown is the already redacted
phrase (or its first words) and fixed labels.
"""
from __future__ import annotations

from typing import Any

from hub.tmux.model import (STATE_ACTIVE, STATE_DEAD, STATE_ERROR,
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


def _window_label(view: PaneView) -> str:
    return f"{view.raw.window_index} · {view.raw.window_name}"


def _view_label(view: PaneView) -> str:
    sig = view.signals
    if sig.private:
        return PRIVATE_LABEL
    phrase = view.phrase
    text = redact(phrase.text) if phrase is not None and phrase.text else ""
    words = str(text).split()
    if words:
        return " ".join(words[:LABEL_WORDS])
    return str(view.raw.command or "")


def _feed_label(view: PaneView, state: str, prev_state: str | None) -> str:
    if view.signals.private:
        return PRIVATE_LABEL
    if state in _TRANSITION_LABELS:
        return _TRANSITION_LABELS[state]
    if prev_state == STATE_ACTIVE and state == STATE_IDLE:
        return "terminó"
    return f"pasó a {state.lower()}"


def activity_document(history_rows: list[tuple[float, str, str, str]],
                      views: list[PaneView], now: float,
                      since: float | None = None) -> dict[str, Any]:
    """Build the ``/api/tmux/activity`` document.

    ``now`` lists panes that are ACTIVO or changed less than 60 seconds ago,
    sorted by age ascending, up to 12. ``feed`` lists history rows with
    ``ts > since`` (last 30 minutes when ``since`` is None) for panes that
    still exist in ``views``, newest first, up to 60.
    """
    now = float(now)
    views_by_key: dict[str, PaneView] = {}
    now_items: list[dict[str, Any]] = []
    for view in views:
        key = view.raw.key
        views_by_key[key] = view
        sig = view.signals
        changed_ago_s = _age_s(now, sig.changed_at)
        if sig.state != STATE_ACTIVE and not (
                changed_ago_s is not None and changed_ago_s < NOW_ACTIVE_S):
            continue
        now_items.append({
            "key": key,
            "host": view.raw.host,
            "tmux_id": _tmux_id(view),
            "window": _window_label(view),
            "light": view.light,
            "state": sig.state,
            "changed_ago_s": changed_ago_s,
            "label": _view_label(view),
        })
    now_items.sort(key=lambda item: (
        item["changed_ago_s"] is None,
        item["changed_ago_s"] if item["changed_ago_s"] is not None else 0))
    now_items = now_items[:NOW_MAX]

    prev_state: dict[str, str] = {}
    enriched: list[tuple[float, str, str, str, str | None, int]] = []
    for index, row in enumerate(history_rows):
        ts, key, state, light = row
        prev = prev_state.get(str(key))
        enriched.append((float(ts), str(key), str(state), str(light), prev, index))
        prev_state[str(key)] = str(state)

    cutoff = now - FEED_WINDOW_S if since is None else float(since)
    selected = [
        item for item in enriched
        if item[0] > cutoff and item[1] in views_by_key
    ]
    selected.sort(key=lambda item: (item[0], item[5]), reverse=True)

    feed: list[dict[str, Any]] = []
    for ts, key, state, light, prev, _index in selected[:FEED_MAX]:
        view = views_by_key[key]
        feed.append({
            "ts": ts,
            "ago_s": int(max(0.0, now - ts)),
            "key": key,
            "host": view.raw.host,
            "tmux_id": _tmux_id(view),
            "window": _window_label(view),
            "light": light,
            "state": state,
            "label": _feed_label(view, state, prev),
        })

    return {
        "version": 1,
        "generated_at": now,
        "now": now_items,
        "feed": feed,
    }
