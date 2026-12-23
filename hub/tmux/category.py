"""Programmatic pane categories (pure, no LLM)."""
from __future__ import annotations

import unicodedata

from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR)

_AGENTS = {"claude", "opencode", "codex", "qwen", "gemini", "cursor-agent",
           "pi", "antigravity"}
_SYSTEM_MONITORS = {"htop", "btop", "top", "nvtop", "glances", "atop",
                    "sensors", "nvidia-smi"}
_FLOW_WORDS = ("monitor", "vigia", "status", "estado", "dashboard", "watch")
_LOG_COMMANDS = {"tail", "journalctl", "less", "lnav"}
_SERVER_WORDS = ("log", "serve", "server", "daemon")
_SERVER_COMMANDS = {"uvicorn", "gunicorn", "node"}
_PACKAGE_RUNNERS = {"npm", "pnpm", "yarn"}
_EDITORS = {"vim", "nvim", "nano", "emacs", "hx"}
_SSH = {"ssh", "mosh"}
_SHELLS = {"bash", "zsh", "sh", "fish", "dash"}


def _fold(value) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _base(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def categorize(command: str, procs, title: str) -> str:
    """Classify a pane from its command, descendant procs and title."""
    if isinstance(procs, str):
        procs = [procs]
    cmd_text = _fold(command)
    cmd_tokens = cmd_text.split()
    cmd_base = _base(cmd_tokens[0]) if cmd_tokens else ""
    proc_names: list[str] = []
    for item in procs or []:
        for token in _fold(item).split():
            base = _base(token)
            if base:
                proc_names.append(base)
    names = ([cmd_base] if cmd_base else []) + proc_names
    title_fold = _fold(title)

    if any(name in _AGENTS for name in names):
        return CAT_AGENT
    if any(name in _SYSTEM_MONITORS for name in names):
        return CAT_SYSTEM_MONITOR
    if (any(word in name for name in names for word in _FLOW_WORDS)
            or any(word in title_fold for word in _FLOW_WORDS)):
        return CAT_FLOW_MONITOR
    if _is_server(cmd_text, cmd_tokens, names, proc_names, title_fold):
        return CAT_SERVER
    if any(name in _EDITORS for name in names):
        return CAT_EDITOR
    if any(name in _SSH for name in names):
        return CAT_SSH
    if cmd_base in _SHELLS and all(name in _SHELLS for name in proc_names):
        return CAT_SHELL_IDLE
    if cmd_base:
        return CAT_SHELL_RUNNING
    return CAT_OTHER


def _is_server(cmd_text: str, cmd_tokens: list[str], names: list[str],
               proc_names: list[str], title_fold: str) -> bool:
    if any(name in _LOG_COMMANDS for name in names):
        return True
    if any(word in name for name in names for word in _SERVER_WORDS):
        return True
    if any(name in _SERVER_COMMANDS for name in names):
        return True
    if (any("http.server" in name for name in names)
            or "http.server" in cmd_text or "http.server" in title_fold):
        return True
    run_words = set(proc_names) | set(cmd_tokens)
    if (any(name in _PACKAGE_RUNNERS for name in names)
            and ("dev" in run_words or "start" in run_words)):
        return True
    return False
