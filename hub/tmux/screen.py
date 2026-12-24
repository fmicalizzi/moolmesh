"""Plain-text normalization of captured tmux screens.

Captures are taken with colours (``capture-pane -e``) so the grey suggestion
Claude Code preloads in its input box (``ESC[2m``) and OpenCode's input box
can be told apart from text the user actually typed.  The typed text never
leaves this module: ``typed_text`` extracts it for hashing, and ``normalize``
keeps only a fixed marker in the plain screen.
"""
from __future__ import annotations

import re

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"              # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC
    r"|\x1b[@-Z\\-_]"                       # single-character escapes
)
_CONTROL_RE = re.compile(r"[\x0e\x0f]")
_SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")
PROMPT = "❯"
SUGGESTION_CODE = "\x1b[2m"
UNSENT_MARK = "[texto escrito sin enviar]"
BOX_CHAR = "┃"


def _clean(text: str) -> str:
    return _CONTROL_RE.sub("", _ANSI_RE.sub("", text))


def _is_claude_input(raw: str) -> bool:
    clean = _ANSI_RE.sub("", raw)
    if clean.lstrip(" \t\xa0").startswith(BOX_CHAR):
        return False
    return clean.lstrip(" \t\xa0│").startswith(PROMPT)


def _claude_written(raw: str) -> str:
    """Text after Claude's prompt, without the grey suggestion."""
    prompt_at = raw.find(PROMPT)
    if prompt_at < 0:
        return ""
    cut = raw.find(SUGGESTION_CODE, prompt_at)
    head = raw[:cut] if cut >= 0 else raw
    clean = _clean(head).replace("\xa0", "")
    after = clean[clean.find(PROMPT) + 1:]
    return after.strip(" \t│┃")


def _input_line(raw: str) -> str | None:
    """Rewrite Claude's input line, or return ``None`` if it is not one."""
    clean = _ANSI_RE.sub("", raw)
    if not clean.lstrip(" \t\xa0│┃").startswith(PROMPT):
        return None
    written = _claude_written(raw)
    if written:
        return f"{PROMPT} {UNSENT_MARK}"
    return PROMPT


def _sgr_segments(raw: str) -> list[tuple[str, bool]]:
    """Split a line into ``(text, is_placeholder)`` runs from SGR styles."""
    segments: list[tuple[str, bool]] = []
    dim = False
    fg_gray = False
    pos = 0
    for match in _SGR_RE.finditer(raw):
        text = raw[pos:match.start()]
        if text:
            segments.append((text, dim or fg_gray))
        params = match.group(1)
        codes = ([int(part) if part.isdigit() else 0
                  for part in params.split(";")] if params else [0])
        index = 0
        while index < len(codes):
            code = codes[index]
            if code == 0:
                dim = False
                fg_gray = False
            elif code == 2:
                dim = True
            elif code == 22:
                dim = False
            elif code == 39:
                fg_gray = False
            elif 30 <= code <= 37:
                fg_gray = False
            elif code == 90:
                fg_gray = True
            elif 91 <= code <= 97:
                fg_gray = False
            elif code == 38:
                fg_gray = False
                if index + 1 < len(codes):
                    if codes[index + 1] == 2 and index + 4 < len(codes):
                        r, g, b = codes[index + 2:index + 5]
                        spread = max(r, g, b) - min(r, g, b)
                        mid = (r + g + b) // 3
                        fg_gray = spread <= 12 and 50 <= mid <= 200
                        index += 4
                    elif codes[index + 1] == 5 and index + 2 < len(codes):
                        fg_gray = 236 <= codes[index + 2] <= 250
                        index += 2
                    else:
                        index += 1
            elif code == 48:
                if index + 1 < len(codes):
                    if codes[index + 1] == 2:
                        index += 4
                    elif codes[index + 1] == 5:
                        index += 2
                    else:
                        index += 1
            index += 1
        pos = match.end()
    tail = raw[pos:]
    if tail:
        segments.append((tail, dim or fg_gray))
    return segments


def _box_line_text(raw: str) -> str:
    """Written text of one OpenCode box line, dropping grey placeholders."""
    segments = _sgr_segments(raw)
    kept = "".join(text for text, placeholder in segments if not placeholder)
    clean = _clean(kept).replace(BOX_CHAR, "").replace("\xa0", " ")
    return clean.strip()


def _opencode_layout(lines: list[str]) -> tuple[int | None, list[int]]:
    """Find the OpenCode input box: (bottom-border index, block indices)."""
    for border_idx in range(len(lines) - 1, -1, -1):
        clean = _ANSI_RE.sub("", lines[border_idx]).lstrip(" \t")
        if not clean.startswith("╹▀"):
            continue
        block: list[int] = []
        idx = border_idx - 1
        while idx >= 0:
            clean_line = _ANSI_RE.sub("", lines[idx]).lstrip(" \t")
            if clean_line.startswith(BOX_CHAR):
                block.append(idx)
                idx -= 1
            else:
                break
        block.reverse()
        return border_idx, block
    return None, []


def _opencode_written(lines: list[str], block: list[int]) -> str:
    if len(block) < 2:
        return ""
    written: list[str] = []
    for index in block[:-1]:  # the last line is the agent · model status
        text = _box_line_text(lines[index])
        if text:
            written.append(text)
    return "\n".join(written)


def typed_text(ansi: str) -> str:
    """Text the user typed in the pane's agent input box, or ``""``."""
    lines = (ansi or "").split("\n")
    for raw in reversed(lines):
        if _is_claude_input(raw):
            return _claude_written(raw)
    _, block = _opencode_layout(lines)
    return _opencode_written(lines, block)


def normalize(ansi: str) -> str:
    """Plain text of a coloured capture, without the user's typed text."""
    lines = (ansi or "").split("\n")
    _, block = _opencode_layout(lines)
    box_content = set(block[:-1]) if len(block) > 1 else set()
    # Only the last prompt line is Claude's input box; earlier "❯" lines are
    # prompts already sent, kept as plain text (same line typed_text reads).
    input_at = next((i for i in range(len(lines) - 1, -1, -1)
                     if _is_claude_input(lines[i])), None)
    out: list[str] = []
    for index, raw in enumerate(lines):
        if index in box_content:
            if _box_line_text(raw):
                out.append(f"{BOX_CHAR} {UNSENT_MARK}")
            else:
                out.append(BOX_CHAR)
            continue
        marked = _input_line(raw) if index == input_at else None
        out.append(marked if marked is not None else _clean(raw))
    return "\n".join(out)
