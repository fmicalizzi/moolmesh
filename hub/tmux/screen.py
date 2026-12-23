"""Plain-text normalization of captured tmux screens.

Captures are taken with colours (``capture-pane -e``) so the grey suggestion
Claude Code preloads in its input box (``ESC[2m``) can be told apart from text
the user actually typed.  Everything else is stripped down to plain text.
"""
from __future__ import annotations

import re

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"              # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC
    r"|\x1b[@-Z\\-_]"                       # single-character escapes
)
_CONTROL_RE = re.compile(r"[\x0e\x0f]")
PROMPT = "❯"
SUGGESTION_CODE = "\x1b[2m"
UNSENT_MARK = "[texto escrito sin enviar]"


def _clean(text: str) -> str:
    return _CONTROL_RE.sub("", _ANSI_RE.sub("", text))


def _input_line(raw: str) -> str | None:
    """Rewrite Claude's input line, or return ``None`` if it is not one."""
    if not _ANSI_RE.sub("", raw).lstrip(" \t\xa0│┃").startswith(PROMPT):
        return None
    prompt_at = raw.find(PROMPT)
    cut = raw.find(SUGGESTION_CODE, prompt_at)
    head = raw[:cut] if cut >= 0 else raw
    clean = _clean(head).replace("\xa0", "")
    written = clean[clean.find(PROMPT) + 1:].strip()
    if written:
        return f"{PROMPT} {UNSENT_MARK} {written}"
    return PROMPT


def normalize(ansi: str) -> str:
    """Plain text of a coloured capture, without Claude's grey suggestion."""
    lines = []
    for raw in (ansi or "").split("\n"):
        marked = _input_line(raw)
        lines.append(marked if marked is not None else _clean(raw))
    return "\n".join(lines)
