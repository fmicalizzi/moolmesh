"""Agent-aware tmux pattern registry (TOML, stdlib ``tomllib``).

Defaults ship next to this module in ``patterns_default.toml`` inside the
package.  An optional user file (by default
``~/.moolmesh/tmux-patterns.toml``) is merged on top.

Merge rule, per table and per key:

- a list from the user **replaces** the default list of that key
  (``[agents.claude] needs_you = [...]`` replaces the whole list);
- a key ending in ``_extra`` **appends** its list to the default list
  (``needs_you_extra = [...]`` adds patterns without touching the rest);
- a scalar (``verificado``) replaces the default value;
- a new ``[agents.<name>]`` table adds a new agent.

An unparseable user file or an invalid regex logs a warning and falls back to
the built-in defaults; it never raises.  Results are cached per user file path
and modification time.  Regexes are Python ``re`` patterns compiled as written
(use inline ``(?i)`` for case-insensitive matching).
"""
from __future__ import annotations

import copy
import os
import re
import tomllib
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path

from hub.log import get

log = get("tmux.patterns")

DEFAULT_USER_PATH = "~/.moolmesh/tmux-patterns.toml"
_DEFAULT_FILE = "patterns_default.toml"

_AGENT_KEYS = frozenset(
    ("commands", "process_args", "needs_you", "working", "error", "verificado"))
_GENERAL_KEYS = frozenset(("needs_you", "working"))
_SHELL_KEYS = frozenset(("error",))
_QUESTION_KEYS = frozenset(("asks", "options"))
_CATEGORY_KEYS = frozenset((
    "flow_words", "system_monitors", "log_commands", "server_words",
    "server_commands", "package_runners", "editors", "ssh", "shells"))


@dataclass(frozen=True)
class AgentPatterns:
    """Patterns of one agent, all regexes already compiled."""
    name: str
    commands: tuple[str, ...] = ()
    process_args: tuple[str, ...] = ()
    needs_you: tuple[re.Pattern[str], ...] = ()
    working: tuple[re.Pattern[str], ...] = ()
    error: tuple[re.Pattern[str], ...] = ()
    verificado: bool = False


@dataclass(frozen=True)
class Categories:
    """Fixed vocabulary used by :func:`hub.tmux.category.categorize`."""
    flow_words: tuple[str, ...] = ()
    system_monitors: tuple[str, ...] = ()
    log_commands: tuple[str, ...] = ()
    server_words: tuple[str, ...] = ()
    server_commands: tuple[str, ...] = ()
    package_runners: tuple[str, ...] = ()
    editors: tuple[str, ...] = ()
    ssh: tuple[str, ...] = ()
    shells: tuple[str, ...] = ()


@dataclass(frozen=True)
class Patterns:
    """The loaded registry: agents, general rules, shell errors, categories."""
    agents: dict[str, AgentPatterns]
    general_needs_you: tuple[re.Pattern[str], ...] = ()
    general_working: tuple[re.Pattern[str], ...] = ()
    shell_error: tuple[re.Pattern[str], ...] = ()
    categories: Categories = Categories()
    question_asks: tuple[str, ...] = ()     # raw regex sources (hub.tmux.question)
    question_options: tuple[str, ...] = ()
    user_path: str = ""

    @property
    def agent_commands(self) -> set[str]:
        return {cmd for agent in self.agents.values()
                for cmd in agent.commands}

    @property
    def shells(self) -> tuple[str, ...]:
        return self.categories.shells

    def process_arg_needles(self) -> tuple[str, ...]:
        """Every ``process_args`` substring, unique, in agent order."""
        out: list[str] = []
        seen: set[str] = set()
        for agent in self.agents.values():
            for needle in agent.process_args:
                low = needle.lower()
                if low and low not in seen:
                    seen.add(low)
                    out.append(needle)
        return tuple(out)

    def find_agent(self, command: str, procs=(), proc_args=()) -> (
            AgentPatterns | None):
        """Agent of a pane: by command, child process name or matched args."""
        cmd = _norm_name(command)
        if cmd:
            for agent in self.agents.values():
                if cmd in agent.commands:
                    return agent
        for item in _as_list(procs):
            name = _norm_name(item)
            if not name:
                continue
            for agent in self.agents.values():
                if name in agent.commands:
                    return agent
        for item in _as_list(proc_args):
            low = str(item or "").strip().lower()
            if not low:
                continue
            for agent in self.agents.values():
                for needle in agent.process_args:
                    pattern = needle.lower()
                    if pattern and pattern in low:
                        return agent
        return None

    def is_agent(self, command: str, procs=(), proc_args=()) -> bool:
        return self.find_agent(command, procs, proc_args) is not None

    def is_shell(self, command: str) -> bool:
        return _norm_name(command) in self.categories.shells


def _as_list(value) -> list:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _norm_name(value) -> str:
    """Lowercase command basename of the first word (``/usr/bin/htop``)."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    token = text.split()[0]
    return token.rsplit("/", 1)[-1]


def _load_default_raw() -> dict:
    text = resources.files("hub.tmux").joinpath(_DEFAULT_FILE).read_text(
        encoding="utf-8")
    return tomllib.loads(text)


def _empty_agent() -> dict:
    return {key: [] for key in _AGENT_KEYS if key != "verificado"} | {
        "verificado": False}


def _copy_raw(raw: dict) -> dict:
    return copy.deepcopy(raw)


def _merge_section(target: dict, data: dict, known: frozenset[str],
                   context: str) -> None:
    for key, value in data.items():
        if not isinstance(key, str):
            raise ValueError(f"{context}: clave no textual")
        if key.endswith("_extra"):
            base = key[:-6]
            if base not in known or base == "verificado":
                log.warning("%s: clave desconocida %s, se ignora", context, key)
                continue
            target[base] = list(target.get(base, [])) + _str_list(
                value, f"{context}.{key}")
            continue
        if key not in known:
            log.warning("%s: clave desconocida %s, se ignora", context, key)
            continue
        if key == "verificado":
            if not isinstance(value, bool):
                raise ValueError(f"{context}.verificado: se esperaba booleano")
            target[key] = value
        else:
            target[key] = _str_list(value, f"{context}.{key}")


def _str_list(value, context: str) -> list[str]:
    if not isinstance(value, list) or any(
            not isinstance(item, str) for item in value):
        raise ValueError(f"{context}: se esperaba una lista de textos")
    return list(value)


def _merge_user(default_raw: dict, user_raw: dict, path: str) -> dict:
    merged = _copy_raw(default_raw)
    merged.setdefault("general", {"needs_you": [], "working": []})
    merged.setdefault("agents", {})
    merged.setdefault("shell", {"error": []})
    merged.setdefault("categories", {})
    merged.setdefault("question", {"asks": [], "options": []})
    for key, value in user_raw.items():
        if key == "version":
            continue
        if key == "agents":
            if not isinstance(value, dict):
                raise ValueError("agents: se esperaba una tabla")
            for name, fields in value.items():
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("agents: nombre de agente inválido")
                if not isinstance(fields, dict):
                    raise ValueError(f"agents.{name}: se esperaba una tabla")
                agent_key = name.strip().lower()
                target = merged["agents"].setdefault(agent_key, _empty_agent())
                _merge_section(target, fields, _AGENT_KEYS,
                               f"{path}: agents.{agent_key}")
        elif key == "general":
            if not isinstance(value, dict):
                raise ValueError("general: se esperaba una tabla")
            _merge_section(merged["general"], value, _GENERAL_KEYS,
                           f"{path}: general")
        elif key == "shell":
            if not isinstance(value, dict):
                raise ValueError("shell: se esperaba una tabla")
            _merge_section(merged["shell"], value, _SHELL_KEYS,
                           f"{path}: shell")
        elif key == "question":
            if not isinstance(value, dict):
                raise ValueError("question: se esperaba una tabla")
            _merge_section(merged["question"], value, _QUESTION_KEYS,
                           f"{path}: question")
        elif key == "categories":
            if not isinstance(value, dict):
                raise ValueError("categories: se esperaba una tabla")
            _merge_section(merged["categories"], value, _CATEGORY_KEYS,
                           f"{path}: categories")
        else:
            log.warning("%s: tabla desconocida %s, se ignora", path, key)
    return merged


def _compile_list(values: list[str], context: str) -> tuple[re.Pattern, ...]:
    out: list[re.Pattern] = []
    for source in values:
        try:
            out.append(re.compile(source))
        except re.error as exc:
            raise ValueError(
                f"{context}: regex inválida {source!r}: {exc}") from exc
    return tuple(out)


def _build_patterns(raw: dict) -> Patterns:
    general = raw.get("general") or {}
    agents: dict[str, AgentPatterns] = {}
    for name, fields in (raw.get("agents") or {}).items():
        if not isinstance(name, str) or not isinstance(fields, dict):
            raise ValueError("agents: entrada inválida")
        agents[name.strip().lower()] = AgentPatterns(
            name=name.strip().lower(),
            commands=tuple(
                cmd.strip().lower() for cmd in fields.get("commands", [])
                if isinstance(cmd, str) and cmd.strip()),
            process_args=tuple(
                str(item).strip() for item in fields.get("process_args", [])
                if str(item).strip()),
            needs_you=_compile_list(
                fields.get("needs_you", []), f"agents.{name}.needs_you"),
            working=_compile_list(
                fields.get("working", []), f"agents.{name}.working"),
            error=_compile_list(
                fields.get("error", []), f"agents.{name}.error"),
            verificado=bool(fields.get("verificado", False)),
        )
    shell = raw.get("shell") or {}
    cats = raw.get("categories") or {}

    def words(key: str) -> tuple[str, ...]:
        return tuple(str(item) for item in cats.get(key, []) if str(item))

    categories = Categories(
        flow_words=words("flow_words"),
        system_monitors=words("system_monitors"),
        log_commands=words("log_commands"),
        server_words=words("server_words"),
        server_commands=words("server_commands"),
        package_runners=words("package_runners"),
        editors=words("editors"),
        ssh=words("ssh"),
        shells=tuple(item.lower() for item in words("shells")),
    )
    question = raw.get("question") or {}
    asks = [str(item) for item in question.get("asks", []) if str(item)]
    options = [str(item) for item in question.get("options", []) if str(item)]
    _compile_list(asks + options, "question")      # validate only
    return Patterns(
        agents=agents,
        question_asks=tuple(asks),
        question_options=tuple(options),
        general_needs_you=_compile_list(
            general.get("needs_you", []), "general.needs_you"),
        general_working=_compile_list(
            general.get("working", []), "general.working"),
        shell_error=_compile_list(shell.get("error", []), "shell.error"),
        categories=categories,
    )


_default_raw_cache: dict | None = None
_default_patterns: Patterns | None = None
_cache: dict[tuple[str, int, int], Patterns] = {}


def _default() -> tuple[dict, Patterns]:
    global _default_raw_cache, _default_patterns
    if _default_patterns is None:
        _default_raw_cache = _load_default_raw()
        _default_patterns = _build_patterns(_default_raw_cache)
    return _default_raw_cache, _default_patterns


def clear_cache() -> None:
    """Drop cached user loads (tests and manual reloads)."""
    _cache.clear()


def load_patterns(user_path: str | Path = DEFAULT_USER_PATH) -> Patterns:
    """Built-in patterns merged with the user's TOML file.

    The user file is optional.  Lists replace per key, except keys ending in
    ``_extra`` whose lists append.  Bad TOML or an invalid regex logs a
    warning and returns the built-in defaults.  Cached by user file mtime.
    """
    default_raw, default_patterns = _default()
    path = os.path.expanduser(str(user_path)) if user_path is not None else ""
    try:
        stat = os.stat(path) if path else None
    except OSError:
        stat = None
    if stat is None:
        return default_patterns
    key = (path, int(stat.st_mtime_ns), int(stat.st_size))
    cached = _cache.get(key)
    if cached is not None:
        return cached
    try:
        with open(path, "rb") as handle:
            user_raw = tomllib.load(handle)
    except (OSError, ValueError) as exc:
        log.warning("no pude leer patrones de usuario %s: %s; uso defaults",
                    path, exc)
        result = default_patterns
    else:
        try:
            result = replace(
                _build_patterns(_merge_user(default_raw, user_raw, path)),
                user_path=path)
        except ValueError as exc:
            log.warning("patrones de usuario inválidos en %s: %s; uso defaults",
                        path, exc)
            result = default_patterns
    if len(_cache) >= 64:
        _cache.clear()
    _cache[key] = result
    return result
