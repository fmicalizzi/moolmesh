"""Live activity data for the tmux observer.

Pure functions over history rows, feed rows and current pane views: no tmux
calls, no LLM calls and no screen text. The only text shown is the already
redacted phrase (or its first words), feed event text and fixed labels.
"""
from __future__ import annotations

from typing import Any

from hub.config import masked_label
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR,
                            STATE_IDLE, STATE_STUCK, STATE_WAITING, PaneView,
                            mask_visible_names)
from hub.tmux.redact import redact

NOW_ACTIVE_S = 60
NOW_MAX = 12
FEED_WINDOW_S = 30 * 60
FEED_MAX = 60
DEFAULT_FEED_HOURS = 24.0
DEFAULT_HISTORY_DAYS = 7.0
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
LABEL_WORDS = 6
PRIVATE_LABEL = "oculto por privacidad"
TYPING_TEXT = "tú escribiendo"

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


def _state_text(state: str, prev_state: str | None, light: str,
                prev_light: str | None, private: bool = False) -> str:
    if private:
        return PRIVATE_LABEL
    if light == LIGHT_GREEN:
        return "empezó a trabajar"
    if prev_light == LIGHT_GREEN and light == LIGHT_AMBER:
        return "terminó"
    if light == LIGHT_RED:
        return "te necesita"
    if prev_light == LIGHT_AMBER and light == LIGHT_GREY:
        return "visto"
    if state in _TRANSITION_LABELS:
        return _TRANSITION_LABELS[state]
    if prev_state == STATE_ACTIVE and state == STATE_IDLE:
        return "terminó"
    return f"pasó a {state.lower()}"


def _feed_text(view: PaneView, state: str, prev_state: str | None,
               light: str, prev_light: str | None) -> str:
    return _state_text(state, prev_state, light, prev_light,
                       private=bool(view.signals.private))


def _clamp_limit(limit) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    if value <= 0:
        return DEFAULT_LIMIT
    return min(value, MAX_LIMIT)


def _normalize_feed_row(row) -> dict[str, Any] | None:
    if isinstance(row, dict):
        try:
            ts = float(row.get("ts"))
        except (TypeError, ValueError):
            return None
        return {
            "ts": ts,
            "pane_key": str(row.get("pane_key", row.get("key", ""))),
            "kind": str(row.get("kind", "")),
            "text": str(row.get("text", "") or ""),
            "window_key": str(row.get("window_key", "") or ""),
            "category": str(row.get("category", "") or ""),
            "tmux_id": str(row.get("tmux_id", "") or ""),
            "order": 0,
        }
    if isinstance(row, (tuple, list)) and len(row) >= 7:
        try:
            ts = float(row[0])
        except (TypeError, ValueError):
            return None
        return {
            "ts": ts,
            "pane_key": str(row[1]),
            "kind": str(row[2]),
            "text": str(row[3] or ""),
            "window_key": str(row[4] or ""),
            "category": str(row[5] or ""),
            "tmux_id": str(row[6] or ""),
            "order": 0,
        }
    return None


def _view_meta(view: PaneView, hide_project_names: bool) -> dict[str, Any]:
    raw = view.raw
    sig = view.signals
    wname = str(raw.window_name or "")
    mapped = masked_label(wname, True) if hide_project_names else wname
    private = bool(sig.private)
    folder = (raw.path.rstrip("/").rsplit("/", 1)[-1] if raw.path else "")
    return {
        "key": raw.key,
        "host": raw.host,
        "window_key": _mute_key(view),
        "window_name": wname,
        "window_index": raw.window_index,
        "tmux_id": _tmux_id(view),
        "category": _entry_category(view),
        "label": PRIVATE_LABEL if private else mapped,
        "window": f"{raw.window_index} · {mapped}",
        "private": private,
        "light": view.light,
        "state": sig.state,
        "folder": folder,
        "view": view,
    }


def _meta_from_parts(key: str, window_key: str, category: str,
                     tmux_id: str, hide_project_names: bool,
                     base: dict[str, Any] | None = None) -> dict[str, Any]:
    base = base or {}
    parts = window_key.split(":", 2) if window_key else []
    host = parts[0] if len(parts) >= 2 else (
        base.get("host") or (key.split("/", 1)[0] if "/" in key else ""))
    wname = parts[2] if len(parts) == 3 else str(base.get("window_name", ""))
    if not wname:
        wname = str(base.get("window_name", ""))
    widx = (tmux_id.split(".", 1)[0] if "." in tmux_id
            else str(base.get("window_index", "")))
    category = category or str(base.get("category", ""))
    tmux_id = tmux_id or str(base.get("tmux_id", ""))
    mapped = masked_label(wname, True) if hide_project_names and wname else wname
    private = bool(base.get("private", False))
    if private:
        label = PRIVATE_LABEL
    else:
        label = mapped or str(base.get("label", ""))
    if widx and mapped:
        window = f"{widx} · {mapped}"
    else:
        window = mapped or str(base.get("window", ""))
    return {
        "key": key,
        "host": host,
        "window_key": window_key or str(base.get("window_key", "")),
        "window_name": wname,
        "window_index": widx,
        "tmux_id": tmux_id,
        "category": category,
        "label": label,
        "window": window,
        "private": private,
        "light": base.get("light", LIGHT_GREY),
        "state": str(base.get("state", "")),
        "folder": str(base.get("folder", "")),
        "view": base.get("view"),
    }


def _mask_entry_text(text: str, meta: dict[str, Any],
                     hide_project_names: bool) -> str:
    clean = redact(str(text or ""))
    if hide_project_names:
        names = [meta.get("window_name", ""), meta.get("folder", "")]
        clean = mask_visible_names(clean, names, True)
    return redact(clean)


def activity_document(history_rows: list[tuple[float, str, str, str]],
                      views: list[PaneView], now: float,
                      since: float | None = None,
                      muted: set[str] | None = None,
                      hide_project_names: bool = False,
                      feed_rows: list | None = None,
                      before: float | None = None,
                      limit: int | None = None,
                      feed_hours: float = DEFAULT_FEED_HOURS,
                      history_days: float = DEFAULT_HISTORY_DAYS,
                      attention: bool = False,
                      hide_cats: list[str] | set[str] | None = None,
                      hide_labels: list[str] | set[str] | None = None,
                      only_label: str | None = None,
                      hide_hosts: list[str] | set[str] | None = None,
                      only_host: str | None = None,
                      kinds: list[str] | set[str] | None = None
                      ) -> dict[str, Any]:
    """Build the ``/api/tmux/activity`` document.

    ``now`` lists panes that are ACTIVO, changed less than 60 seconds ago or
    are typing, sorted by age ascending, up to 12. ``feed`` merges state
    changes (from ``history_rows``) and phrase/typing events (``feed_rows``),
    newest first; it defaults to the last ``feed_hours`` hours and ``limit``
    entries (max 500). ``before`` pages strictly backwards, ``since`` keeps
    the incremental poll semantics. ``more`` says whether older eligible
    entries exist, and ``last`` is the newest known event even outside the
    window. ``muted`` excludes muted window keys; ``hide_project_names``
    masks names. ``hide_hosts``/``only_host`` filter by machine, and
    ``hide_labels``/``only_label`` accept ``host/label`` to scope a project
    filter to one machine (a bare label applies to every machine).
    """
    now = float(now)
    feed_hours = float(feed_hours or DEFAULT_FEED_HOURS)
    history_days = float(history_days or DEFAULT_HISTORY_DAYS)
    limit_value = _clamp_limit(limit)
    muted_set = set(muted or ())
    hide_cats_set = {str(c) for c in (hide_cats or []) if str(c)}
    hide_hosts_set = {str(host) for host in (hide_hosts or []) if str(host)}
    only_host_value = str(only_host) if only_host else None
    hide_labels_all: set[str] = set()
    hide_labels_by_host: dict[str, set[str]] = {}
    for token in (hide_labels or []):
        text = str(token)
        if not text:
            continue
        if "/" in text:
            host, label = text.split("/", 1)
            if host and label:
                hide_labels_by_host.setdefault(host, set()).add(label)
                continue
        hide_labels_all.add(text)
    only_label_host: str | None = None
    only_label_value: str | None = None
    if only_label:
        token = str(only_label)
        if "/" in token:
            host, label = token.split("/", 1)
            if host and label:
                only_label_host = host
                only_label_value = label
        if only_label_value is None:
            only_label_value = token
    kinds_set = ({str(kind) for kind in kinds}
                 if kinds is not None else None)

    def common_ok(item: dict[str, Any]) -> bool:
        host = str(item.get("host", ""))
        if host in hide_hosts_set:
            return False
        if only_host_value is not None and host != only_host_value:
            return False
        if str(item.get("category", "")) in hide_cats_set:
            return False
        label = str(item.get("label", ""))
        if label in hide_labels_all:
            return False
        if label in hide_labels_by_host.get(host, ()):
            return False
        if only_label_value is not None:
            if only_label_host is not None and host != only_label_host:
                return False
            if label != only_label_value:
                return False
        return True

    views_by_key: dict[str, PaneView] = {}
    view_metas: dict[str, dict[str, Any]] = {}
    now_items: list[dict[str, Any]] = []
    for view in views:
        key = view.raw.key
        views_by_key[key] = view
        meta = _view_meta(view, hide_project_names)
        view_metas[key] = meta
        if meta["window_key"] in muted_set:
            continue
        if not common_ok(meta):
            continue
        sig = view.signals
        att = view.attention
        attn = getattr(att, "attention", "nada") if att is not None else "nada"
        typing_now = bool(getattr(att, "typing", False)) if att is not None else False
        # Typing is presence, not attention: it stays in "now" with the
        # attention filter on.
        if attention and attn not in ("te_necesita", "para_revisar") and not typing_now:
            continue
        changed_ago_s = _age_s(now, sig.changed_at)
        typing = bool(getattr(att, "typing", False)) if att is not None else False
        needs_look = attention and attn in ("te_necesita", "para_revisar")
        if (sig.state != STATE_ACTIVE and not (
                changed_ago_s is not None and changed_ago_s < NOW_ACTIVE_S)
                and not typing and not needs_look):
            continue
        if typing:
            now_text = TYPING_TEXT
        else:
            now_text = _view_text(view)
            now_text = mask_visible_names(
                now_text, [meta["window_name"], meta["folder"]],
                hide_project_names)
        now_items.append({
            "key": key,
            "host": view.raw.host,
            "tmux_id": _tmux_id(view),
            "window": meta["window"],
            "label": meta["label"],
            "category": meta["category"],
            "light": view.light,
            "state": sig.state,
            "changed_ago_s": changed_ago_s,
            "text": now_text,
            "typing": typing,
        })
    now_items.sort(key=lambda item: (
        not item.get("typing"),
        item["changed_ago_s"] is None,
        item["changed_ago_s"] if item["changed_ago_s"] is not None else 0))
    now_items = now_items[:NOW_MAX]

    normalized_feed = []
    for index, row in enumerate(feed_rows or []):
        item = _normalize_feed_row(row)
        if item is None:
            continue
        item["order"] = index
        normalized_feed.append(item)
    normalized_feed.sort(key=lambda row: (row["ts"], row["order"]))
    feed_meta: dict[str, dict[str, str]] = {}
    for row in normalized_feed:
        key = row["pane_key"]
        previous = feed_meta.get(key, {})
        feed_meta[key] = {
            "window_key": row["window_key"] or previous.get("window_key", ""),
            "category": row["category"] or previous.get("category", ""),
            "tmux_id": row["tmux_id"] or previous.get("tmux_id", ""),
        }

    def meta_for_feed(row: dict[str, Any]) -> dict[str, Any]:
        key = row["pane_key"]
        base = view_metas.get(key)
        if base is None and key in feed_meta:
            info = feed_meta[key]
            base = _meta_from_parts(key, info["window_key"],
                                    info["category"], info["tmux_id"],
                                    hide_project_names)
        elif base is not None:
            base = dict(base)
        return _meta_from_parts(
            key, row["window_key"], row["category"], row["tmux_id"],
            hide_project_names, base)

    def meta_for_history(key: str) -> dict[str, Any]:
        if key in view_metas:
            return view_metas[key]
        if key in feed_meta:
            info = feed_meta[key]
            return _meta_from_parts(key, info["window_key"],
                                    info["category"], info["tmux_id"],
                                    hide_project_names)
        return _meta_from_parts(key, "", "", "", hide_project_names)

    history: list[tuple[float, str, str, str, int]] = []
    for index, row in enumerate(history_rows or []):
        try:
            ts = float(row[0])
        except (TypeError, ValueError, IndexError):
            continue
        if len(row) < 4:
            continue
        history.append((ts, str(row[1]), str(row[2]), str(row[3]), index))
    history.sort(key=lambda item: (item[0], item[4]))
    history_by_key: dict[str, list[tuple[float, str]]] = {}
    for ts, key, _state, light, _idx in history:
        history_by_key.setdefault(key, []).append((ts, light))

    def light_at(key: str, ts: float) -> str:
        found = LIGHT_GREY
        for hts, hlight in history_by_key.get(key, []):
            if hts > ts:
                break
            found = hlight
        return found

    events: list[tuple[float, int, dict[str, Any]]] = []
    seq = 0
    prev_state: dict[str, str] = {}
    prev_light: dict[str, str] = {}
    for ts, key, state, light, _idx in history:
        previous_s = prev_state.get(key)
        previous_l = prev_light.get(key)
        prev_state[key] = state
        prev_light[key] = light
        meta = meta_for_history(key)
        if meta["window_key"] in muted_set:
            continue
        text = _state_text(state, previous_s, light, previous_l,
                           private=meta.get("private", False))
        resolution = (previous_l in (LIGHT_RED, LIGHT_AMBER)
                      and light not in (LIGHT_RED, LIGHT_AMBER))
        entry = {
            "ts": ts,
            "key": key,
            "kind": "estado",
            "label": meta["label"],
            "category": meta["category"],
            "tmux_id": meta["tmux_id"],
            "window": meta["window"],
            "light": light,
            "text": _mask_entry_text(text, meta, hide_project_names),
            "ago_s": int(max(0.0, now - ts)),
            "host": meta["host"],
            "state": state,
            "_resolution": resolution,
            "_resolution_text": ("visto" if previous_l == LIGHT_AMBER
                                 else "resuelto") if resolution else "",
        }
        events.append((ts, seq, entry))
        seq += 1

    for row in normalized_feed:
        meta = meta_for_feed(row)
        if meta["window_key"] in muted_set:
            continue
        key = row["pane_key"]
        ts = row["ts"]
        kind = row["kind"]
        text = row["text"]
        if kind == "escribiendo" and not text:
            text = TYPING_TEXT
        view = views_by_key.get(key)
        state = view.signals.state if view is not None else ""
        light = view.light if view is not None else light_at(key, ts)
        entry = {
            "ts": ts,
            "key": key,
            "kind": kind,
            "label": meta["label"],
            "category": meta["category"],
            "tmux_id": meta["tmux_id"],
            "window": meta["window"],
            "light": light,
            "text": _mask_entry_text(text, meta, hide_project_names),
            "ago_s": int(max(0.0, now - ts)),
            "host": meta["host"],
            "state": state,
        }
        events.append((ts, seq, entry))
        seq += 1

    events.sort(key=lambda item: (item[0], item[1]), reverse=True)
    all_entries = [entry for _ts, _seq, entry in events]

    def is_attention_entry(entry: dict[str, Any]) -> bool:
        if entry["kind"] != "estado":
            return False
        if entry.get("_resolution"):
            return True
        return entry.get("light") in (LIGHT_RED, LIGHT_AMBER)

    def public_entry(entry: dict[str, Any]) -> dict[str, Any]:
        out = {key: value for key, value in entry.items()
               if not key.startswith("_")}
        if attention and entry.get("_resolution"):
            out["text"] = entry.get("_resolution_text") or out["text"]
        return out

    def last_of(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not entries:
            return None
        newest = entries[0]
        return {
            "label": newest["label"],
            "tmux_id": newest["tmux_id"],
            "ago_s": newest["ago_s"],
        }

    filtered_entries = []
    for entry in all_entries:
        if not common_ok(entry):
            continue
        if attention and not is_attention_entry(entry):
            continue
        if kinds_set is not None and entry["kind"] not in kinds_set:
            continue
        filtered_entries.append(entry)

    last = last_of(filtered_entries)
    attention_entries = [
        entry for entry in all_entries
        if entry["kind"] == "estado"
        and entry.get("light") in (LIGHT_RED, LIGHT_AMBER)
        and common_ok(entry)]
    last_attention = last_of(attention_entries)

    retention_lower = now - history_days * 86400.0
    if since is not None:
        eligible = [entry for entry in filtered_entries
                    if entry["ts"] > float(since)
                    and entry["ts"] >= retention_lower]
    elif before is not None:
        eligible = [entry for entry in filtered_entries
                    if entry["ts"] < float(before)
                    and entry["ts"] >= retention_lower]
    else:
        lower = max(now - feed_hours * 3600.0, retention_lower)
        eligible = [entry for entry in filtered_entries
                    if lower <= entry["ts"] <= now]
    page_source = eligible[:limit_value]
    page = [public_entry(entry) for entry in page_source]
    more = len(eligible) > len(page_source)

    return {
        "version": 1,
        "generated_at": now,
        "now": now_items,
        "feed": page,
        "more": more,
        "last": last,
        "last_attention": last_attention,
    }
