"""Programmatic signals: state and traffic light of a pane without an LLM."""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from hub.config import (TMUX_PRIVACY_MATCH_DEFAULT, TMUX_PRIVACY_MATCHES,
                        masked_label)
from hub.log import get
from hub.tmux.location import describe
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR, STATE_IDLE,
                            STATE_STUCK, STATE_WAITING, AgentLink, PaneRaw,
                            Signals)
from hub.tmux.patterns import load_patterns

log = get("tmux.signals")

_SPINNERS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏✻✶✳✢·*◐◓◑◒|/\\-"
_SPINNER_LINE_RE = re.compile(r"(?m)^([ \t]*)[%s]" % re.escape(_SPINNERS))
_CLOCK_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_TOKENS_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*[kKmM]?\s*tokens?\b", re.IGNORECASE)
_ARROW_COUNTER_RE = re.compile(r"↓\s*\d+(?:\.\d+)?\s*[kKmM]?")
_DURATION_RE = re.compile(
    r"\(?\b\d+(?:\.\d+)?\s*(?:h|m|s)\b"
    r"(?:\s+\d+(?:\.\d+)?\s*(?:h|m|s)\b)*\)?",
    re.IGNORECASE)
_PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*%")
_PROVIDER_ALIASES = {"cursor-agent": "cursor", "agy": "antigravity"}


def _provider_name(agent_name: str) -> str:
    return _PROVIDER_ALIASES.get(agent_name, agent_name)


def _normalized_screen(text: str) -> str:
    out = text or ""
    out = _SPINNER_LINE_RE.sub(r"\1", out)
    out = _CLOCK_RE.sub("<time>", out)
    out = _TOKENS_RE.sub("<tokens>", out)
    out = _ARROW_COUNTER_RE.sub("<tokens>", out)
    out = _DURATION_RE.sub("<dur>", out)
    out = _PERCENT_RE.sub("<pct>", out)
    return out


def fingerprint(text: str) -> str:
    """sha1 of a pane screen after dropping spinners, clocks and counters."""
    normalized = _normalized_screen(text)
    return hashlib.sha1(normalized.encode("utf-8", "replace")).hexdigest()


def bottom(text: str, n: int = 15) -> list[str]:
    """The last ``n`` non-empty lines of ``text``."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines[-n:] if n > 0 else []


def privacy_match_mode(match: str | None) -> str:
    """Effective privacy match mode; anything unknown falls back to substring."""
    word = str(match or "").strip().lower()
    return word if word in TMUX_PRIVACY_MATCHES else TMUX_PRIVACY_MATCH_DEFAULT


def is_private(path: str, terms: list[str],
               match: str = TMUX_PRIVACY_MATCH_DEFAULT) -> bool:
    """Whether ``path`` matches any privacy term.

    ``substring`` (default) keeps the historical case-insensitive substring
    comparison. ``segment`` requires a term to equal a whole ``/``-separated
    segment of the path (case-insensitive; surrounding spaces in the term are
    ignored); a term containing ``/`` never equals a single segment.
    """
    low = (path or "").lower()
    if privacy_match_mode(match) == "segment":
        segments = low.split("/")
        for term in terms:
            needle = str(term).strip().lower()
            if needle and needle in segments:
                return True
        return False
    return any(term.lower() in low for term in terms if term)


def privacy_report(paths: list[str], terms: list[str],
                   match: str = TMUX_PRIVACY_MATCH_DEFAULT) -> dict:
    """Per-term privacy counts over paths; never returns paths or pane data."""
    mode = privacy_match_mode(match)
    clean_paths = [str(path or "") for path in paths]
    clean_terms = [str(term) for term in terms if str(term).strip()]
    per_term = [
        {"term": term,
         "panes": sum(1 for path in clean_paths
                      if is_private(path, [term], mode))}
        for term in clean_terms
    ]
    return {
        "match": mode,
        "panes": len(clean_paths),
        "private": sum(1 for path in clean_paths
                       if is_private(path, clean_terms, mode)),
        "terms": per_term,
    }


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
                 clock=time.time, patterns=None,
                 privacy_match: str = TMUX_PRIVACY_MATCH_DEFAULT):
        self.stuck_after = stuck_after
        self.silent_after = silent_after
        self.idle_agent_after = idle_agent_after
        self.hide_project_names = hide_project_names
        self.denylist = list(denylist or [])
        self.privacy_match = privacy_match_mode(privacy_match)
        self.home = home
        self.local_hosts = set(local_hosts) if local_hosts is not None else None
        self.clock = clock
        self.patterns = patterns if patterns is not None else load_patterns()
        self._seen: dict[str, tuple[str, float]] = {}
        self._first_seen: dict[str, float] = {}

    def update(self, raws: list[PaneRaw],
               agents: dict[str, AgentLink] | None = None) -> dict[str, Signals]:
        now = self.clock()
        out: dict[str, Signals] = {}
        seen: dict[str, tuple[str, float]] = {}
        first_seen: dict[str, float] = {}
        for raw in raws:
            key = raw.key
            digest = fingerprint(raw.content or "")
            prev = self._seen.get(key)
            if prev is None:
                changed_at = 0.0
                since = now
            elif prev[0] != digest:
                changed_at = now
                since = now
            else:
                changed_at = prev[1]
                since = self._first_seen.get(key, now)
            seen[key] = (digest, changed_at)
            first_seen[key] = since
            out[key] = self._evaluate(raw, digest, changed_at, since, now,
                                      agents)
        self._seen = seen
        self._first_seen = first_seen
        return out

    def _evaluate(self, raw: PaneRaw, digest: str, changed_at: float,
                  since: float, now: float,
                  agents: dict[str, AgentLink] | None) -> Signals:
        text = raw.content or ""
        tail = bottom(text)
        command = (raw.command or "").strip()
        patterns = self.patterns
        agent = patterns.find_agent(command, raw.procs, raw.proc_args)
        provider = _provider_name(agent.name) if agent is not None else ""
        is_shell = patterns.is_shell(command)
        waiting = patterns.general_needs_you + (
            agent.needs_you if agent is not None else ())
        working = patterns.general_working + (
            agent.working if agent is not None else ())
        errors = (patterns.shell_error if is_shell else ()) + (
            agent.error if agent is not None else ())
        reasons: list[str] = []
        state = STATE_IDLE
        light = LIGHT_GREY

        if raw.dead:
            state, light = STATE_DEAD, LIGHT_RED
            reasons.append("proceso terminado")
        elif any(pat.search(line) for pat in waiting for line in tail):
            state, light = STATE_WAITING, LIGHT_RED
            reasons.append("pide permiso")
        elif any(pat.search(line) for pat in errors
                 for line in bottom(text, 6)):
            state, light = STATE_ERROR, LIGHT_RED
            reasons.append("error al final")
        elif any(pat.search(line) for pat in working for line in tail):
            if now - since >= self.stuck_after:
                state, light = STATE_STUCK, LIGHT_RED
                reasons.append(f"sin cambios hace {_minutes(now, since)} min")
            else:
                state, light = STATE_ACTIVE, LIGHT_GREEN
                reasons.append("trabajando")
        elif agent is not None:
            if now - since < self.idle_agent_after:
                state, light = STATE_IDLE, LIGHT_AMBER
                reasons.append("terminó, espera instrucción")
        elif not is_shell:
            if now - since >= self.silent_after:
                state, light = STATE_IDLE, LIGHT_AMBER
                reasons.append(f"sin salida hace {_minutes(now, since)} min")
            else:
                state, light = STATE_IDLE, LIGHT_GREEN
                reasons.append("trabajando")

        path = raw.path or ""
        private = is_private(path, self.denylist, self.privacy_match)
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

        link = agents.get(raw.pane_id) if agents else None
        return Signals(
            state=state,
            light=light,
            reasons=reasons,
            content_hash=digest,
            changed_at=changed_at,
            project=project,
            location=location,
            private=private,
            agent=link,
            provider=provider,
            unchanged_since=since,
        )
