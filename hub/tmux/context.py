"""Turn a raw tmux capture into compact, redacted context for the LLM."""
from __future__ import annotations

import re

from hub.tmux.redact import redact

_BORDER_CHARS = "│┃┆┊║╎╏▕▏"
_ORNAMENT_CHARS = set("─━═▀▄█■⬝╭╮╰╯┌┐└┘├┤┬┴┼╹╻")
_SPACES_RE = re.compile(r" {3,}")
AGENT_SECTION = "--- últimos mensajes de la sesión ---"


def clean(text: str) -> str:
    """Strip TUI box borders and ornament-only lines, normalize spacing."""
    if not text:
        return ""
    table = str.maketrans("", "", _BORDER_CHARS)
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.translate(table)
        line = _SPACES_RE.sub("  ", line).rstrip()
        stripped = line.strip()
        if stripped and all(ch in _ORNAMENT_CHARS or ch == " " for ch in stripped):
            continue
        if not stripped:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        lines.append(line)
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def build(content: str, agent_text: str = "", max_chars: int = 6000,
          agent_max_chars: int = 3000) -> str:
    """Build the LLM context from a pane capture and optional agent messages.

    The capture and the agent text are cleaned and redacted before being cut
    to their tails; the joined result is redacted again.
    """
    body = redact(clean(content))
    if max_chars <= 0:
        body = ""
    elif len(body) > max_chars:
        body = body[-max_chars:]
    parts: list[str] = []
    if body:
        parts.append(body)
    if agent_text:
        agent = redact(agent_text)
        if agent_max_chars <= 0:
            agent = ""
        elif len(agent) > agent_max_chars:
            agent = agent[-agent_max_chars:]
        parts.append(AGENT_SECTION)
        parts.append(agent)
    return redact("\n".join(parts))


def tail_lines(content: str, n: int = 40) -> list[str]:
    """The last ``n`` lines of the cleaned, redacted capture."""
    if n <= 0:
        return []
    return redact(clean(content)).splitlines()[-n:]
