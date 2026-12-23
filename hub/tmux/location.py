"""Readable, privacy-aware description of where a pane stands."""
from __future__ import annotations

import os
import re

from hub.config import masked_label
from hub.log import get

log = get("tmux.location")

_REMOTE_HOME_RE = re.compile(r"^/(?:home|Users)/[^/]+$")
_TMP = "/tmp"
_CACHE_LIMIT = 512
_project_cache: dict[tuple[str, str], str] = {}

ROOT_LABEL = "raíz del sistema"
HOME_LABEL = "home"


def _find_project(path: str, home: str) -> str:
    """Nearest folder with a ``.git`` entry, stopping before home or ``/``."""
    key = (path, home)
    if key in _project_cache:
        return _project_cache[key]
    inside_home = home != "/" and path.startswith(home + "/")
    stop = home if inside_home else "/"
    current = path
    found = ""
    while current and current not in (stop, "/"):
        try:
            os.stat(os.path.join(current, ".git"))
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.debug("no pude leer .git en %s: %s", current, exc)
            break
        else:
            found = os.path.basename(current)
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    if len(_project_cache) >= _CACHE_LIMIT:
        _project_cache.pop(next(iter(_project_cache)))
    _project_cache[key] = found
    return found


def _is_tmp(path: str) -> bool:
    return path == _TMP or path.startswith(_TMP + "/")


def describe(path: str, *, local: bool, home: str,
             hide_project_names: bool = False) -> str:
    """Human-readable location of ``path``; remote paths never touch the disk."""
    if not path:
        return ""
    norm = path.rstrip("/") or "/"
    if norm == "/":
        return ROOT_LABEL

    if local:
        home_norm = (home or "").rstrip("/") or "/"
        if norm == home_norm:
            return HOME_LABEL
        inside_home = home_norm != "/" and norm.startswith(home_norm + "/")
        if inside_home:
            project = _find_project(norm, home_norm)
            if project:
                return f"proyecto {masked_label(project, hide_project_names)}"
            relative = norm[len(home_norm):].lstrip("/")
            levels = [part for part in relative.split("/") if part]
            if 1 <= len(levels) <= 2:
                if hide_project_names:
                    levels = [masked_label(part, True) for part in levels]
                return "~/" + "/".join(levels)
            return f"carpeta {masked_label(levels[-1], hide_project_names)}"
        if _is_tmp(norm):
            return _TMP
        project = _find_project(norm, home_norm)
        if project:
            return f"proyecto {masked_label(project, hide_project_names)}"
        base = norm.rsplit("/", 1)[-1]
        return f"carpeta {masked_label(base, hide_project_names)}"

    if _REMOTE_HOME_RE.match(norm):
        return HOME_LABEL
    if _is_tmp(norm):
        return _TMP
    base = norm.rsplit("/", 1)[-1]
    return f"carpeta {masked_label(base, hide_project_names)}"
