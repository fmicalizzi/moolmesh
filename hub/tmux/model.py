"""Shared data model of the tmux observer.

Every module of ``hub.tmux`` speaks these types:

- ``collector`` turns ``tmux list-panes`` / ``capture-pane`` output (local or
  over SSH) into :class:`PaneRaw` rows;
- ``signals`` keeps a :class:`SignalTracker` that turns raw rows into
  :class:`Signals` (programmatic state and light, no LLM);
- ``llm`` / ``scheduler`` produce a :class:`Phrase` per pane and a summary per
  window;
- ``service`` joins them into :class:`PaneView` and the ``/api/tmux`` document
  (see :func:`api_document`).

The model keeps the ids tmux needs to act on a pane later (host, pane id),
but nothing in this package writes to a pane: the observer is read-only.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from hub.config import masked_label
from hub.tmux.redact import redact

# Traffic lights, most severe first. The UI and the API use these exact words.
LIGHT_RED = "rojo"      # needs the user: permission/question, (y/n), error at the bottom, dead, stuck
LIGHT_AMBER = "ambar"   # finished and waiting for the next instruction, long silence, LLM says "revisar"
LIGHT_GREEN = "verde"   # working normally
LIGHT_GREY = "gris"     # idle, nothing to do
LIGHTS = (LIGHT_RED, LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY)
_SEVERITY = {light: rank for rank, light in enumerate(LIGHTS)}  # 0 = most severe

# Programmatic states (no LLM).
STATE_WAITING = "ESPERA"    # asks for permission or a (y/n) answer
STATE_ACTIVE = "ACTIVO"     # an agent is working ("esc to interrupt" and the like)
STATE_IDLE = "QUIETO"       # anything else
STATE_ERROR = "ERROR"       # an error at the bottom of the screen
STATE_DEAD = "MUERTO"       # tmux says pane_dead
STATE_STUCK = "TRABADO"     # ACTIVO with no screen change for ``stuck_after`` seconds
STATES = (STATE_WAITING, STATE_ACTIVE, STATE_IDLE, STATE_ERROR, STATE_DEAD, STATE_STUCK)


def severity(light: str) -> int:
    """0 for ``rojo`` … 3 for ``gris``; an unknown word counts as ``gris``."""
    return _SEVERITY.get(light, _SEVERITY[LIGHT_GREY])


def worst(lights: list[str] | tuple[str, ...]) -> str:
    """The most severe light of a list (``gris`` for an empty list)."""
    return min(lights, key=severity) if lights else LIGHT_GREY


def merge_light(programmatic: str, llm: str | None) -> str:
    """Final light of a pane.

    The programmatic rule goes first. The LLM may raise the level or refine
    it, but it never turns off a programmatic red: a red stays red. Without
    a valid LLM light the programmatic one stands.
    """
    if programmatic == LIGHT_RED:
        return LIGHT_RED
    if llm in LIGHTS:
        return llm
    return programmatic if programmatic in LIGHTS else LIGHT_GREY


# Pane categories: each one has its own shape in the page (most to least
# prominent). The programmatic guess comes first; the LLM may correct it.
CAT_AGENT = "agente"
CAT_SYSTEM_MONITOR = "monitor_sistema"
CAT_FLOW_MONITOR = "monitor_flujo"
CAT_SERVER = "servidor"
CAT_SHELL_RUNNING = "shell_ejecutando"
CAT_SHELL_IDLE = "shell_inactiva"
CAT_EDITOR = "editor"
CAT_SSH = "ssh"
CAT_OTHER = "otro"
CATEGORIES = (CAT_AGENT, CAT_SYSTEM_MONITOR, CAT_FLOW_MONITOR, CAT_SERVER,
              CAT_SHELL_RUNNING, CAT_SHELL_IDLE, CAT_EDITOR, CAT_SSH, CAT_OTHER)

# Relative path of the /api/tmux JSON Schema; also served as schema_url.
API_SCHEMA_URL = "/api/tmux/schema"


@dataclass
class PaneRaw:
    """One pane as tmux reports it, plus its captured screen.

    ``content`` is the raw capture (``capture-pane -p -J``); it never leaves
    the process unredacted and is never stored in tmux.db.
    """
    host: str                 # "devbox" for the local machine, the ssh alias otherwise
    session: str
    window_index: int
    window_name: str
    window_id: str            # "@3"
    pane_id: str              # "%35"
    pane_index: int
    pid: int
    command: str              # pane_current_command
    path: str                 # pane_current_path
    title: str
    active: bool
    dead: bool
    window_activity: int      # epoch seconds
    width: int
    height: int
    content: str = ""
    pane_top: int = 0          # visual row in the window (pane_top)
    pane_left: int = 0         # visual column in the window (pane_left)
    procs: list[str] = field(default_factory=list)  # descendant process names (basenames only; never stored)
    window_active: bool = False       # the pane's window is the active one
    session_attached: int = 0         # clients attached to the pane's session
    client_activity: int = 0          # newest client activity in the session (epoch)
    input_hash: str = ""              # sha1 of the user's unsent input (never the text)
    role: str = ""                    # tmux user option @mool-role (pane, else window/session); "" = auto
    role_label: str = ""              # tmux user option @rol (pane, else window/session): visible label
    proc_args: list[str] = field(default_factory=list)  # matched process_args substrings only (never full args)

    @property
    def key(self) -> str:
        """Stable id of the pane across sweeps: ``<host>/<pane_id>``."""
        return f"{self.host}/{self.pane_id}"


@dataclass
class AgentLink:
    """The agent session running in a pane, when it can be mapped."""
    provider: str             # "claude", "opencode", "codex", "qwen", "pi", "cursor", "antigravity", …
    session_id: str
    name: str = ""            # the session's display name, if any
    status: str = ""          # the agent's own status word ("busy", "idle", …)
    confidence: str = "exacto"  # "exacto" (Claude's own registry) | "probable" (provider + folder + timing)
    last_event_at: float | None = None  # epoch of the session's newest event in events.db (read-only)


@dataclass
class Signals:
    """Programmatic reading of a pane (no LLM)."""
    state: str                # one of STATES
    light: str                # one of LIGHTS
    reasons: list[str] = field(default_factory=list)   # short Spanish chips: "pide permiso", "error al final"
    content_hash: str = ""
    changed_at: float = 0.0   # epoch seconds of the last screen change
    project: str = ""         # folder name of the pane's path (masked under hide_project_names)
    location: str = ""        # readable place the pane stands in: "raíz del sistema", "home", "proyecto acme", "/tmp"
    category: str = "otro"    # one of CATEGORIES (programmatic; the LLM may correct it)
    private: bool = False     # path falls in a privacy-denylisted project: no content goes anywhere
    agent: AgentLink | None = None
    provider: str = ""        # provider identified by the agent pattern (e.g. "claude")
    unchanged_since: float | None = None  # epoch first seen with this unchanged screen


@dataclass
class Phrase:
    """The LLM's reading of a pane (or of a window, for summaries)."""
    text: str                 # Spanish, at most 120 characters
    light: str | None = None  # the LLM's light, merged with merge_light()
    reason: str = ""          # the LLM's "motivo"
    generated_at: float = 0.0
    server: str = ""          # "srv-a" / "srv-b" / "" when built without an LLM
    content_hash: str = ""    # the pane content hash the phrase was made from
    error: str = ""           # last error while refreshing it (the old text is kept)
    detail: str = ""          # concrete data behind the phrase, at most ~300 characters (popover)
    # Window summary v2 extras (empty on pane phrases).
    bullets: list[str] = field(default_factory=list)
    full_text: str = ""
    pane_ids: list[str] = field(default_factory=list)
    revision: int = 0
    bullet_panes: list[int] = field(default_factory=list)


@dataclass
class PaneView:
    """What the view shows for one pane."""
    raw: PaneRaw
    signals: Signals
    phrase: Phrase | None = None
    attention: Any = None

    @property
    def light(self) -> str:
        # The light is the attention tracker's; without it the pane is grey.
        attention = self.attention
        if attention is None:
            return LIGHT_GREY
        light = getattr(attention, "light", None)
        return light if light in LIGHTS else LIGHT_GREY


@dataclass
class HostStatus:
    host: str
    local: bool
    status: str = "ok"        # "ok" | "sin conexión" | "sin sesiones" | "sin tmux"
    error: str = ""
    scanned_at: float = 0.0


def _age(now: float, then: float) -> int | None:
    return int(max(0.0, now - then)) if then else None


def collapse(text: object) -> str:
    """Single line with normalized whitespace."""
    return " ".join(str(text or "").split())


# Window summary limits (re-exported by ``hub.tmux.summary``).
SUMMARY_LIMIT = 120
SUMMARY_BULLET_LIMIT = 160
SUMMARY_MAX_BULLETS = 4
SUMMARY_FULL_LIMIT = 400


def cut_words(text: str, limit: int) -> str:
    """Cut ``text`` to at most ``limit`` characters without splitting a word."""
    clean = collapse(text)
    if limit <= 0:
        return ""
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    if not clean[limit].isspace():
        space = cut.rfind(" ")
        if space > 0:
            cut = cut[:space]
    return cut.rstrip()


def mask_visible_names(text: str, names, hide_project_names: bool) -> str:
    """Replace real project/window names with their masked alias."""
    if not hide_project_names or not text:
        return str(text or "")
    out = str(text)
    clean = sorted({str(name) for name in (names or []) if str(name)},
                   key=len, reverse=True)
    for name in clean:
        alias = masked_label(name, True)
        pattern = rf"(?<!\w){re.escape(name)}(?!\w)"
        out = re.sub(pattern, lambda _m, a=alias: a, out,
                     flags=re.IGNORECASE)
    return out


def served_window_key(host: str, session: str, window_name: str,
                      hide_project_names: bool) -> str:
    """The window key as served to clients (hashed when names are hidden)."""
    if hide_project_names:
        digest = hashlib.sha1(
            str(window_name).encode("utf-8", "replace")).hexdigest()[:10]
        return f"{host}:{session}:#{digest}"
    return f"{host}:{session}:{window_name}"


def api_document(hosts: list[HostStatus], panes: list[PaneView],
                 summaries: dict[str, Phrase], llm_status: dict[str, Any],
                 now: float,
                 orders: dict[str, list[str]] | None = None, *,
                 agent_url: str = "",
                 hide_project_names: bool = False,
                 muted: set[str] | None = None,
                 pending_windows: set[str] | None = None) -> dict[str, Any]:
    """The ``/api/tmux`` JSON document (contract version 1).

    ``pending_windows`` is the service's set of window keys
    (``"<host>/<session>/<window_id>"``) whose summary has a real change
    not yet reflected (dirty, in flight or last attempt failed); with it
    ``summary_pending`` is exact. Without it (direct callers) pending is
    estimated from phrase and light timestamps.

    ``summaries`` maps ``"<host>/<session>/<window_id>"`` to the window's
    summary. ``agent_url`` is the base URL of the sessions view ("" means
    the same origin). ``muted`` is the set of muted window keys, and
    ``orders`` maps ``"<host>:<session>"`` to saved window keys
    (``<host>:<session>:<window_name>``). Shape::

        {"version": 1, "generated_at": epoch,
         "schema_url": "/api/tmux/schema",
         "counts": {"rojo": n, "ambar": n, "verde": n, "gris": n,
                    "te_necesita": n, "para_revisar": n,
                    "trabajando": n, "quietos": n},
         "llm": {...llm_status...},
         "hosts": [{"host", "local", "status", "error", "scanned_at",
                    "sessions": [{"name", "custom_order", "windows": [{
                        "index", "name", "id", "label", "mute_key", "muted",
                        "light", "activity", "needs", "review", "dots",
                        "summary", "summary_age_s", "summary_updated_at",
                        "summary_revision", "summary_pane_ids",
                        "summary_bullets", "summary_full",
                        "summary_pending", "summary_error", "highlights",
                        "last_activity": null |
                        {"key", "command", "changed_ago_s", "phrase"},
                        "panes": [{
                            "key", "pane_id", "index", "tmux_id", "top",
                            "left", "command", "category", "project",
                            "location", "detail", "state", "activity",
                            "attention", "typing", "light", "reason", "reasons",
                            "provider", "state_since_s",
                            "finished_ago_s", "seen", "changed_ago_s",
                            "unchanged_since_s", "role_label",
                            "phrase", "phrase_age_s", "phrase_error",
                            "private", "agent": null | {"provider",
                            "session_id", "name", "status", "confidence",
                            "last_event_ago_s", "url"}}]}]}]}]}

    ``light`` on a pane is the attention tracker's light (``gris`` without
    attention); the window ``light`` equals its ``activity``: ``verde`` if
    any pane works, else ``ambar`` if any is for review, else ``gris``.
    ``provider`` is the agent provider named by the pattern registry (empty
    when no agent pattern matched). ``state_since_s`` is seconds since the
    attention light last changed (``None`` without attention). ``changed_ago_s``
    is ``None`` when the screen never changed since the daemon started;
    ``unchanged_since_s`` is seconds since the pane was first seen with its
    current unchanged screen (``None`` without data).
    ``dots`` are the pane lights in tmux index order. ``counts`` carries the
    Model B counters plus the colour counters for compatibility. When a
    session has a saved ``orders`` entry (``custom_order`` true), its
    windows listed there come first in that order and the rest follow by
    tmux index; a window's ``index`` and its panes' order never change.
    With ``hide_project_names`` window ``name``/``label`` are masked, the
    window ``mute_key`` is ``<host>:<session>:#<sha1(name)[:10]>`` and
    visible text masks the known project/window names. ``role_label`` is the
    pane's optional ``@rol`` label (empty when unset), redacted and masked
    like the other visible text.
    """
    counts = {light: 0 for light in LIGHTS}
    counts.update({"te_necesita": 0, "para_revisar": 0,
                   "trabajando": 0, "quietos": 0})
    muted_set = set(muted or ())
    tree: dict[str, dict[str, dict[str, Any]]] = {}
    window_real_keys: dict[tuple[str, str, str], str] = {}
    window_latest: dict[tuple[str, str, str], float] = {}
    global_mask_names: list[str] = []
    for view in panes:
        raw = view.raw
        folder = (raw.path.rstrip("/").rsplit("/", 1)[-1] if raw.path else "")
        for name in (raw.window_name, folder):
            if name and name not in global_mask_names:
                global_mask_names.append(name)
    for view in sorted(panes, key=lambda v: (v.raw.host, v.raw.session,
                                             v.raw.window_index,
                                             v.raw.pane_index)):
        raw, sig, ph, att = view.raw, view.signals, view.phrase, view.attention
        light = view.light
        counts[light] += 1
        activity = getattr(att, "activity", "quieto") if att is not None else "quieto"
        attention = getattr(att, "attention", "nada") if att is not None else "nada"
        typing = bool(getattr(att, "typing", False)) if att is not None else False
        finished_at = getattr(att, "finished_at", None) if att is not None else None
        state_since_at = (getattr(att, "light_changed_at", None)
                          if att is not None else None)
        state_since_s = (int(max(0.0, now - state_since_at))
                         if state_since_at is not None else None)
        seen = bool(getattr(att, "seen", False)) if att is not None else False
        if attention == "te_necesita":
            counts["te_necesita"] += 1
        elif attention == "para_revisar":
            counts["para_revisar"] += 1
        if activity == "trabajando":
            counts["trabajando"] += 1
        elif activity in ("quieto", "muerto"):
            counts["quietos"] += 1
        agent = None
        if sig.agent:
            agent = {"provider": sig.agent.provider, "session_id": sig.agent.session_id,
                     "name": sig.agent.name, "status": sig.agent.status,
                     "confidence": sig.agent.confidence,
                     "last_event_ago_s": _age(now, sig.agent.last_event_at)
                     if sig.agent.last_event_at else None,
                     "url": f"{agent_url}/?session={sig.agent.session_id}"}
        sessions = tree.setdefault(raw.host, {})
        windows = sessions.setdefault(raw.session, {})
        window_real = f"{raw.host}:{raw.session}:{raw.window_name}"
        window_served = served_window_key(raw.host, raw.session,
                                          raw.window_name, hide_project_names)
        win_name = masked_label(raw.window_name, hide_project_names)
        window_map_key = (raw.host, raw.session, raw.window_id)
        window_real_keys[window_map_key] = window_real
        latest = window_latest.get(window_map_key, 0.0)
        if ph is not None and getattr(ph, "generated_at", 0):
            latest = max(latest, float(ph.generated_at))
        light_changed_at = (getattr(att, "light_changed_at", None)
                            if att is not None else None)
        if light_changed_at:
            latest = max(latest, float(light_changed_at))
        window_latest[window_map_key] = latest

        def mask(text):
            return mask_visible_names(redact(text), global_mask_names,
                                      hide_project_names)

        win = windows.setdefault(raw.window_id, {
            "index": raw.window_index, "name": win_name,
            "id": raw.window_id, "label": win_name,
            "mute_key": window_served,
            "muted": (window_real in muted_set
                      or window_served in muted_set),
            "light": LIGHT_GREY, "activity": LIGHT_GREY,
            "needs": 0, "review": 0, "dots": [],
            "summary": "", "summary_age_s": None,
            "summary_updated_at": None, "summary_revision": 0,
            "summary_pane_ids": [], "summary_bullets": [],
            "summary_full": "", "summary_pending": False,
            "summary_error": None, "highlights": [],
            "last_activity": None, "panes": []})
        win["panes"].append({
            "key": raw.key, "pane_id": raw.pane_id, "index": raw.pane_index,
            "tmux_id": f"{raw.window_index}.{raw.pane_index}",
            "top": raw.pane_top, "left": raw.pane_left,
            "command": raw.command, "category": sig.category,
            "project": sig.project, "location": sig.location,
            "detail": mask(ph.detail) if ph else "", "state": sig.state,
            "activity": activity, "attention": attention, "typing": typing,
            "light": light, "reason": mask(getattr(att, "reason", "") or "")
            if att is not None else "",
            "reasons": [mask(r) for r in sig.reasons],
            "provider": sig.provider,
            "state_since_s": state_since_s,
            "finished_ago_s": _age(now, finished_at),
            "seen": seen,
            "changed_ago_s": _age(now, sig.changed_at),
            "unchanged_since_s": (int(max(0.0, now - sig.unchanged_since))
                                  if sig.unchanged_since is not None else None),
            "phrase": mask(ph.text) if ph else "",
            "phrase_age_s": _age(now, ph.generated_at) if ph else None,
            "phrase_error": mask(ph.error) if ph else "",
            "private": sig.private,
            "role_label": mask(raw.role_label) if raw.role_label else "",
            "agent": agent})
    out_hosts = []
    orders_map = orders or {}
    for hs in hosts:
        sessions_out = []
        for sname, windows in sorted(tree.get(hs.host, {}).items()):
            scope = f"{hs.host}:{sname}"
            has_custom = scope in orders_map
            saved_order = orders_map.get(scope) if has_custom else None
            position = {key: index for index, key
                        in enumerate(saved_order or [])}

            def _window_sort_key(window):
                real_key = window_real_keys.get(
                    (hs.host, sname, window["id"]),
                    window["mute_key"])
                pos = position.get(real_key)
                if pos is not None:
                    return (0, pos, window["index"])
                return (1, window["index"], window["index"])

            wins = sorted(windows.values(),
                          key=_window_sort_key if has_custom
                          else (lambda w: w["index"]))
            for w in wins:
                panes_out = w["panes"]
                working = any(p["activity"] == "trabajando" for p in panes_out)
                review = any(p["attention"] == "para_revisar" for p in panes_out)
                w["activity"] = (LIGHT_GREEN if working else
                                 LIGHT_AMBER if review else LIGHT_GREY)
                w["light"] = w["activity"]
                w["needs"] = sum(1 for p in panes_out
                                 if p["attention"] == "te_necesita")
                w["review"] = sum(1 for p in panes_out
                                  if p["attention"] == "para_revisar")
                w["dots"] = [p["light"] for p in panes_out]
                # The pane that changed most recently, and what it last said.
                recent = [p for p in panes_out if p["changed_ago_s"] is not None]
                if recent:
                    last = min(recent, key=lambda p: p["changed_ago_s"])
                    w["last_activity"] = {"key": last["key"], "command": last["command"],
                                          "changed_ago_s": last["changed_ago_s"],
                                          "phrase": last["phrase"]}
                summ = summaries.get(f"{hs.host}/{sname}/{w['id']}")
                latest = window_latest.get((hs.host, sname, w["id"]), 0.0)
                if summ:
                    summary_time = float(summ.generated_at or 0.0)
                    w["summary"] = cut_words(
                        mask_visible_names(redact(summ.text),
                                           global_mask_names,
                                           hide_project_names), SUMMARY_LIMIT)
                    w["summary_age_s"] = _age(now, summ.generated_at)
                    w["summary_updated_at"] = (
                        summary_time if summ.generated_at else None)
                    w["summary_revision"] = int(
                        getattr(summ, "revision", 0) or 0)
                    w["summary_pane_ids"] = list(
                        getattr(summ, "pane_ids", []) or [])
                    bullets = list(getattr(summ, "bullets", []) or [])
                    # Masked aliases can be longer than the real names:
                    # cut again by word after masking.
                    masked_bullets = [
                        cut_words(mask_visible_names(
                            redact(bullet), global_mask_names,
                            hide_project_names), SUMMARY_BULLET_LIMIT)
                        for bullet in bullets[:SUMMARY_MAX_BULLETS]]
                    w["summary_bullets"] = [b for b in masked_bullets if b]
                    w["summary_full"] = cut_words(mask_visible_names(
                        redact(getattr(summ, "full_text", "") or ""),
                        global_mask_names, hide_project_names),
                        SUMMARY_FULL_LIMIT)
                    w["summary_error"] = (
                        mask_visible_names(redact(summ.error),
                                           global_mask_names,
                                           hide_project_names)
                        if summ.error else None)
                    if pending_windows is not None:
                        w["summary_pending"] = (
                            f"{hs.host}/{sname}/{w['id']}" in pending_windows)
                    else:
                        w["summary_pending"] = latest > summary_time
                else:
                    w["summary_pending"] = bool(panes_out)
                ordered = sorted(
                    enumerate(panes_out),
                    key=lambda pair: (severity(pair[1]["light"]), pair[0]))
                w["highlights"] = [{
                    "key": pane["key"],
                    "pane_id": pane["pane_id"],
                    "tmux_id": pane["tmux_id"],
                    "light": pane["light"],
                    "role_label": pane["role_label"],
                    "phrase": pane["phrase"],
                    "phrase_age_s": pane["phrase_age_s"],
                } for _index, pane in ordered]
            sessions_out.append({"name": sname, "custom_order": has_custom,
                                 "windows": wins})
        out_hosts.append({"host": hs.host, "local": hs.local, "status": hs.status,
                          "error": hs.error, "scanned_at": hs.scanned_at,
                          "sessions": sessions_out})
    return {"version": 1, "generated_at": now,
            "schema_url": API_SCHEMA_URL, "counts": counts,
            "llm": llm_status, "hosts": out_hosts}
