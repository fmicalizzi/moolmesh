"""Programmatic signals: state and traffic light of a pane without an LLM."""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from hub.config import masked_label
from hub.log import get
from hub.tmux.location import describe
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR, STATE_IDLE,
                            STATE_STUCK, STATE_WAITING, AgentLink, PaneRaw,
                            Signals)

log = get("tmux.signals")

AGENT_COMMANDS = {"claude", "opencode", "codex", "qwen", "gemini",
                  "cursor-agent", "pi"}
SHELLS = {"bash", "zsh", "sh", "fish", "dash"}

_WAITING_RE = re.compile(
    r"Permission required|Allow once|Allow always|Do you want to|\(y/n\)|\[y/N\]|\[Y/n\]")
_ACTIVE_RE = re.compile(r"esc (to )?interrupt", re.IGNORECASE)
_ERROR_RE = re.compile(
    r"Traceback \(most recent call last\)|^\s*\w*Error:|^error[:\[]|FAILED|"
    r"command not found|Segmentation fault")


def bottom(text: str, n: int = 15) -> list[str]:
    """The last ``n`` non-empty lines of ``text``."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines[-n:] if n > 0 else []


def is_private(path: str, terms: list[str]) -> bool:
    low = (path or "").lower()
    return any(term.lower() in low for term in terms if term)


def load_denylist(path: str | Path) -> list[str]:
    """Read the privacy denylist: one term per line, ``#`` comments ignored."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        log.debug("no pude leer la denylist %s: %s", path, exc)
        return []
    terms = []
    for line in raw.splitlines():
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(term)
    return terms


def _minutes(now: float, since: float) -> int:
    return int(max(0.0, now - since) // 60)


class SignalTracker:
    """Tracks screen changes per pane and derives state and light."""

    def __init__(self, stuck_after: float = 600, silent_after: float = 600,
                 idle_agent_after: float = 7200,
                 hide_project_names: bool = False,
                 denylist: list[str] | None = None,
                 home: str = str(Path.home()),
                 local_hosts: set[str] | None = None,
                 clock=time.time):
        self.stuck_after = stuck_after
        self.silent_after = silent_after
        self.idle_agent_after = idle_agent_after
        self.hide_project_names = hide_project_names
        self.denylist = list(denylist or [])
        self.home = home
        self.local_hosts = set(local_hosts) if local_hosts is not None else None
        self.clock = clock
        self._seen: dict[str, tuple[str, float]] = {}

    def update(self, raws: list[PaneRaw],
               agents: dict[str, AgentLink] | None = None) -> dict[str, Signals]:
        now = self.clock()
        out: dict[str, Signals] = {}
        seen: dict[str, tuple[str, float]] = {}
        for raw in raws:
            key = raw.key
            digest = hashlib.sha1(
                (raw.content or "").encode("utf-8", "replace")).hexdigest()
            prev = self._seen.get(key)
            if prev is None:
                changed_at = float(raw.window_activity or now)
            elif prev[0] != digest:
                changed_at = now
            else:
                changed_at = prev[1]
            seen[key] = (digest, changed_at)
            out[key] = self._evaluate(raw, digest, changed_at, now, agents)
        self._seen = seen
        return out

    def _evaluate(self, raw: PaneRaw, digest: str, changed_at: float,
                  now: float, agents: dict[str, AgentLink] | None) -> Signals:
        text = raw.content or ""
        tail = bottom(text)
        command = (raw.command or "").strip()
        is_shell = command in SHELLS
        reasons: list[str] = []
        state = STATE_IDLE
        light = LIGHT_GREY

        if raw.dead:
            state, light = STATE_DEAD, LIGHT_RED
            reasons.append("proceso terminado")
        elif any(_WAITING_RE.search(line) for line in tail):
            state, light = STATE_WAITING, LIGHT_RED
            reasons.append("pide permiso")
        elif is_shell and any(_ERROR_RE.search(line) for line in bottom(text, 6)):
            state, light = STATE_ERROR, LIGHT_RED
            reasons.append("error al final")
        elif any(_ACTIVE_RE.search(line) for line in tail):
            if now - changed_at >= self.stuck_after:
                state, light = STATE_STUCK, LIGHT_RED
                reasons.append(f"sin cambios hace {_minutes(now, changed_at)} min")
            else:
                state, light = STATE_ACTIVE, LIGHT_GREEN
                reasons.append("trabajando")
        elif command in AGENT_COMMANDS:
            if now - changed_at < self.idle_agent_after:
                state, light = STATE_IDLE, LIGHT_AMBER
                reasons.append("terminó, espera instrucción")
        elif command not in SHELLS:
            if now - changed_at >= self.silent_after:
                state, light = STATE_IDLE, LIGHT_AMBER
                reasons.append(f"sin salida hace {_minutes(now, changed_at)} min")
            else:
                state, light = STATE_IDLE, LIGHT_GREEN
                reasons.append("trabajando")

        path = raw.path or ""
        private = is_private(path, self.denylist)
        if private:
            project = ""
            location = ""
            reasons.append("oculto por privacidad")
        else:
            name = Path(path.rstrip("/")).name if path else ""
            project = masked_label(name, self.hide_project_names)
            local = self.local_hosts is None or raw.host in self.local_hosts
            location = describe(path, local=local, home=self.home,
                                hide_project_names=self.hide_project_names)

        agent = agents.get(raw.pane_id) if agents else None
        return Signals(
            state=state,
            light=light,
            reasons=reasons,
            content_hash=digest,
            changed_at=changed_at,
            project=project,
            location=location,
            private=private,
            agent=agent,
        )
