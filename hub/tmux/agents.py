"""Mapping tmux panes to agent sessions and reading their recent messages."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from hub.log import get
from hub.sqlite_ro import connect_ro
from hub.tmux.model import AgentLink

log = get("tmux.agents")


def _updated_key(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def load_claude_sessions(directory: Path) -> dict[str, AgentLink]:
    """Map pane id to the Claude session running in it.

    Reads only ``*.json`` files in ``directory`` (never the secrets in the
    ``.key`` files beside them). Unreadable files, invalid JSON and entries
    without a ``tmux`` field are skipped. On duplicate panes the newer
    ``updatedAt`` wins.
    """
    links: dict[str, AgentLink] = {}
    updated: dict[str, float] = {}
    try:
        files = sorted(Path(directory).glob("*.json"))
    except OSError as exc:
        log.debug("no pude listar %s: %s", directory, exc)
        return links
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            log.debug("archivo de sesión ilegible %s: %s", path.name, exc)
            continue
        if not isinstance(data, dict):
            log.debug("archivo de sesión sin objeto JSON: %s", path.name)
            continue
        tmux = data.get("tmux")
        if not isinstance(tmux, str) or "." not in tmux:
            log.debug("archivo de sesión sin campo tmux: %s", path.name)
            continue
        pane_id = tmux.rsplit(".", 1)[-1]
        if not pane_id.startswith("%"):
            log.debug("tmux sin pane id válido en %s: %s", path.name, tmux)
            continue
        stamp = _updated_key(data.get("updatedAt"))
        if pane_id in links and stamp <= updated[pane_id]:
            continue
        links[pane_id] = AgentLink(
            provider="claude",
            session_id=str(data.get("sessionId", "")),
            name=str(data.get("name", "") or ""),
            status=str(data.get("status", "") or ""),
        )
        updated[pane_id] = stamp
    return links


def last_messages(session_id: str, db_path: Path, max_chars: int = 3000) -> str:
    """Tail of a session's recent text, ``max_chars`` characters at most."""
    db = Path(db_path)
    if not db.exists():
        log.debug("events.db ausente: %s", db)
        return ""
    if max_chars <= 0:
        return ""
    conn = None
    try:
        conn = connect_ro(db)
        rows = conn.execute(
            """SELECT e.summary, ec.full_text
               FROM events e
               LEFT JOIN event_content ec ON ec.event_id = e.id
               WHERE e.session_id = ?
               ORDER BY e.id DESC""",
            (session_id,),
        )
        texts: list[str] = []
        total = 0
        for summary, full_text in rows:
            text = full_text if full_text else summary
            if not text:
                continue
            texts.append(text)
            total += len(text)
            if total >= max_chars:
                break
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude leer mensajes de %s: %s", session_id, exc)
        return ""
    finally:
        if conn is not None:
            conn.close()
    joined = "\n".join(reversed(texts))
    return joined[-max_chars:]


def session_counts(session_id: str, db_path: Path) -> tuple[int, int]:
    """Count a session's events and its tool events, read-only.

    Returns ``(events, tool_events)``; ``(0, 0)`` when the session id or the
    database is missing or unreadable.
    """
    db = Path(db_path)
    if not session_id or not db.exists():
        return (0, 0)
    conn = None
    try:
        conn = connect_ro(db)
        row = conn.execute(
            """SELECT COUNT(*),
                      SUM(CASE WHEN tool_name IS NOT NULL
                                AND TRIM(tool_name) != ''
                               THEN 1 ELSE 0 END)
               FROM events WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude contar eventos de %s: %s", session_id, exc)
        return (0, 0)
    finally:
        if conn is not None:
            conn.close()
    if not row:
        return (0, 0)
    return (int(row[0] or 0), int(row[1] or 0))
