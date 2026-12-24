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

from dataclasses import dataclass, field
from typing import Any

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


@dataclass
class PaneView:
    """What the view shows for one pane."""
    raw: PaneRaw
    signals: Signals
    phrase: Phrase | None = None

    @property
    def light(self) -> str:
        # The LLM's light only counts for the very screen it described: once
        # the screen changes, the programmatic light rules until a new phrase
        # arrives (a stale red or grey must not hide a pane that is working).
        fresh = (self.phrase is not None and bool(self.phrase.content_hash)
                 and self.phrase.content_hash == self.signals.content_hash)
        return merge_light(self.signals.light, self.phrase.light if fresh else None)


@dataclass
class HostStatus:
    host: str
    local: bool
    status: str = "ok"        # "ok" | "sin conexión" | "sin sesiones" | "sin tmux"
    error: str = ""
    scanned_at: float = 0.0


def _age(now: float, then: float) -> int | None:
    return int(max(0.0, now - then)) if then else None


def api_document(hosts: list[HostStatus], panes: list[PaneView],
                 summaries: dict[str, Phrase], llm_status: dict[str, Any],
                 now: float, *, agent_url: str = "") -> dict[str, Any]:
    """The ``/api/tmux`` JSON document (contract version 1).

    ``summaries`` maps ``"<host>/<session>/<window_id>"`` to the window's
    summary. ``agent_url`` is the base URL of the sessions view ("" means
    the same origin). Shape::

        {"version": 1, "generated_at": epoch,
         "counts": {"rojo": n, "ambar": n, "verde": n, "gris": n},
         "llm": {...llm_status...},
         "hosts": [{"host", "local", "status", "error", "scanned_at",
                    "sessions": [{"name", "windows": [{
                        "index", "name", "id", "light", "summary",
                        "summary_age_s", "last_activity": null | {"key",
                        "command", "changed_ago_s", "phrase"}, "panes": [{
                            "key", "pane_id", "index", "tmux_id", "top",
                            "left", "command", "category", "project",
                            "location", "detail",
                            "state", "light", "reasons", "changed_ago_s",
                            "phrase", "phrase_age_s", "phrase_error",
                            "private", "agent": null | {"provider",
                            "session_id", "name", "status", "confidence",
                            "last_event_ago_s", "url"}}]}]}]}]}

    ``tmux_id`` is ``"<window_index>.<pane_index>"``; ``index`` stays the
    pane's tmux number.  Panes of a window are ordered by their tmux index
    (0, 1, 2…); windows by their index.  ``top``/``left`` are the pane's
    position, for a layout sketch.
    """
    counts = {light: 0 for light in LIGHTS}
    tree: dict[str, dict[str, dict[str, Any]]] = {}
    for view in sorted(panes, key=lambda v: (v.raw.host, v.raw.session,
                                             v.raw.window_index,
                                             v.raw.pane_index)):
        raw, sig, ph = view.raw, view.signals, view.phrase
        light = view.light
        counts[light] += 1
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
        win = windows.setdefault(raw.window_id, {
            "index": raw.window_index, "name": raw.window_name, "id": raw.window_id,
            "light": LIGHT_GREY, "summary": "", "summary_age_s": None,
            "last_activity": None, "panes": []})
        win["panes"].append({
            "key": raw.key, "pane_id": raw.pane_id, "index": raw.pane_index,
            "tmux_id": f"{raw.window_index}.{raw.pane_index}",
            "top": raw.pane_top, "left": raw.pane_left,
            "command": raw.command, "category": sig.category,
            "project": sig.project, "location": sig.location,
            "detail": redact(ph.detail) if ph else "", "state": sig.state,
            "light": light, "reasons": [redact(r) for r in sig.reasons],
            "changed_ago_s": _age(now, sig.changed_at),
            "phrase": redact(ph.text) if ph else "",
            "phrase_age_s": _age(now, ph.generated_at) if ph else None,
            "phrase_error": redact(ph.error) if ph else "",
            "private": sig.private, "agent": agent})
    out_hosts = []
    for hs in hosts:
        sessions_out = []
        for sname, windows in sorted(tree.get(hs.host, {}).items()):
            wins = sorted(windows.values(), key=lambda w: w["index"])
            for w in wins:
                w["light"] = worst([p["light"] for p in w["panes"]])
                # The pane that changed most recently, and what it last said.
                recent = [p for p in w["panes"] if p["changed_ago_s"] is not None]
                if recent:
                    last = min(recent, key=lambda p: p["changed_ago_s"])
                    w["last_activity"] = {"key": last["key"], "command": last["command"],
                                          "changed_ago_s": last["changed_ago_s"],
                                          "phrase": last["phrase"]}
                summ = summaries.get(f"{hs.host}/{sname}/{w['id']}")
                if summ:
                    w["summary"] = redact(summ.text)
                    w["summary_age_s"] = _age(now, summ.generated_at)
            sessions_out.append({"name": sname, "windows": wins})
        out_hosts.append({"host": hs.host, "local": hs.local, "status": hs.status,
                          "error": hs.error, "scanned_at": hs.scanned_at,
                          "sessions": sessions_out})
    return {"version": 1, "generated_at": now, "counts": counts,
            "llm": llm_status, "hosts": out_hosts}
