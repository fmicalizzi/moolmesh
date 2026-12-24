"""Mapping tmux panes to agent sessions and reading their recent messages."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from hub.log import get
from hub.sqlite_ro import connect_ro
from hub.tmux.model import AgentLink

log = get("tmux.agents")

_PROVIDERS = {
    "claude": "claude",
    "opencode": "opencode",
    "codex": "codex",
    "qwen": "qwen",
    "pi": "pi",
    "gemini": "gemini",
    "cursor-agent": "cursor",
    "cursor": "cursor",
    "antigravity": "antigravity",
}
_ACTIVITY_WINDOW = 7 * 86400.0
_CORRELATION_WINDOW = 120.0
_GIT_ROOT_CACHE: dict[str, str | None] = {}
_GIT_CACHE_LIMIT = 512


def _updated_key(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _provider_token(value: str) -> str | None:
    if not value:
        return None
    base = os.path.basename(str(value).strip()).lower()
    if not base:
        return None
    if base in _PROVIDERS:
        return _PROVIDERS[base]
    stem = os.path.splitext(base)[0]
    return _PROVIDERS.get(stem)


def provider_of(command: str, procs: list[str] | None = None) -> str | None:
    """Provider of a pane, looking at its command first and then descendants."""
    found = _provider_token(command or "")
    if found:
        return found
    for proc in procs or ():
        found = _provider_token(proc)
        if found:
            return found
    return None


def _epoch(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _norm_path(path: str) -> str:
    norm = (path or "").strip().rstrip("/")
    return norm or ("/" if (path or "").strip() else "")


def _git_root(path: str) -> str | None:
    """Nearest ancestor directory with ``.git``, cached per path."""
    norm = _norm_path(path)
    if not norm:
        return None
    if norm in _GIT_ROOT_CACHE:
        return _GIT_ROOT_CACHE[norm]
    current = norm
    found: str | None = None
    while True:
        try:
            if os.path.exists(os.path.join(current, ".git")):
                found = current
                break
        except OSError:
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    if len(_GIT_ROOT_CACHE) >= _GIT_CACHE_LIMIT:
        _GIT_ROOT_CACHE.clear()
    _GIT_ROOT_CACHE[norm] = found
    return found


def _same_tree(path: str, cwd: str) -> bool:
    """Equal, or ancestor/descendant inside the same git repository root."""
    a, b = _norm_path(path), _norm_path(cwd)
    if not a or not b:
        return False
    if a == b:
        return True
    if not (a.startswith(b + "/") or b.startswith(a + "/")):
        return False
    root_a, root_b = _git_root(a), _git_root(b)
    return bool(root_a and root_b and root_a == root_b)


def _cutoff_iso(now: float) -> str:
    return datetime.fromtimestamp(now - _ACTIVITY_WINDOW, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")


def _read_sessions(db: Path, providers: set[str],
                   now: float) -> dict[str, dict]:
    """Recent sessions of the given providers, in one grouped read-only query."""
    conn = None
    rows: list[tuple] = []
    marks = ",".join("?" for _ in providers)
    params = (_cutoff_iso(now), *sorted(providers))
    sql = ("""SELECT provider, session_id, cwd, MAX(timestamp)
              FROM events INDEXED BY idx_events_timestamp
              WHERE timestamp > ? AND provider IN (%s)
              GROUP BY provider, session_id, cwd""" % marks)
    try:
        conn = connect_ro(db)
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such index" not in str(exc).lower():
                raise
            rows = conn.execute(
                sql.replace(" INDEXED BY idx_events_timestamp", ""),
                params).fetchall()
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude leer eventos de %s: %s", db, exc)
        return {}
    finally:
        if conn is not None:
            conn.close()
    sessions: dict[str, dict] = {}
    for provider, session_id, cwd, latest in rows:
        if not session_id:
            continue
        ts = _epoch(latest)
        if ts is None:
            continue
        key = f"{provider}\x00{session_id}"
        rec = sessions.setdefault(key, {
            "provider": provider, "session_id": str(session_id),
            "cwds": set(), "times": [], "last": ts, "recent": True,
        })
        if cwd:
            rec["cwds"].add(str(cwd))
        rec["times"].append(ts)
        if ts > rec["last"]:
            rec["last"] = ts
    return sessions


def last_event_times(session_ids, db_path: Path | str) -> dict[str, float]:
    """Newest event epoch per session id, in one grouped query."""
    ids = sorted({str(sid) for sid in session_ids or () if sid})
    if not ids:
        return {}
    db = Path(db_path)
    if not db.exists():
        return {}
    conn = None
    rows: list[tuple] = []
    try:
        conn = connect_ro(db)
        marks = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"""SELECT session_id, MAX(timestamp)
                FROM events WHERE session_id IN ({marks})
                GROUP BY session_id""",
            tuple(ids),
        ).fetchall()
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude leer últimos eventos de %s: %s", db, exc)
        return {}
    finally:
        if conn is not None:
            conn.close()
    out: dict[str, float] = {}
    for session_id, latest in rows:
        ts = _epoch(latest)
        if session_id and ts is not None:
            out[str(session_id)] = ts
    return out


def session_last_event(session_id: str, db_path: Path | str) -> float | None:
    """Epoch of the newest event of a session, or ``None``."""
    if not session_id:
        return None
    return last_event_times([session_id], db_path).get(str(session_id))


def _nearest(changed_at: float, times: list[float]) -> float | None:
    if not times:
        return None
    return min(abs(ts - changed_at) for ts in times)


def _changed_for(pane, changed_at: dict[str, float] | None) -> float | None:
    if not changed_at:
        return None
    for key in (pane.pane_id, pane.key):
        value = changed_at.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


def _resolve_timed(panes: list, pool: dict[str, dict],
                   changed_at: dict[str, float] | None
                   ) -> dict[str, str]:
    """Assign candidate sessions to ambiguous panes by screen-change timing."""
    result: dict[str, str] = {}
    free = dict(pool)
    pending = []
    for pane in panes:
        ts = _changed_for(pane, changed_at)
        if ts is not None:
            pending.append((pane, ts))
    while pending and free:
        proposals: dict[str, tuple[float, str]] = {}
        dropped: set[str] = set()
        for pane, ts in pending:
            distances = []
            for sid, rec in free.items():
                dist = _nearest(ts, rec["times"])
                if dist is not None and dist <= _CORRELATION_WINDOW:
                    distances.append((dist, sid))
            if not distances:
                dropped.add(pane.pane_id)
                continue
            distances.sort()
            best = distances[0][0]
            tied = [(d, sid) for d, sid in distances
                    if abs(d - best) <= 1e-6]
            if len(tied) != 1:
                dropped.add(pane.pane_id)
                continue
            proposals[pane.pane_id] = (best, tied[0][1])
        by_session: dict[str, list[tuple[float, str]]] = {}
        for pid, (dist, sid) in proposals.items():
            by_session.setdefault(sid, []).append((dist, pid))
        assigned = False
        for sid, claims in by_session.items():
            claims.sort()
            best = claims[0][0]
            winners = [pid for d, pid in claims if abs(d - best) <= 1e-6]
            if len(winners) == 1:
                result[winners[0]] = sid
                free.pop(sid, None)
                assigned = True
            else:
                dropped.update(winners)
        pending = [(p, ts) for p, ts in pending
                   if p.pane_id not in result and p.pane_id not in dropped]
        if not assigned:
            break
    return result


def map_other_agents(panes: list, events_db: Path | str, now: float,
                     changed_at: dict[str, float] | None = None
                     ) -> dict[str, AgentLink]:
    """Map panes to sessions in events.db by provider, folder and timing."""
    panes = list(panes or [])
    if not panes:
        return {}
    db = Path(events_db)
    if not db.exists():
        return {}
    pane_provider: dict[str, str] = {}
    for pane in panes:
        provider = provider_of(pane.command, getattr(pane, "procs", None))
        if provider:
            pane_provider[pane.pane_id] = provider
    if not pane_provider:
        return {}
    sessions = _read_sessions(db, set(pane_provider.values()), now)
    if not sessions:
        return {}
    candidates: dict[str, list[dict]] = {}
    for pane in panes:
        provider = pane_provider.get(pane.pane_id)
        if not provider:
            continue
        found = [
            rec for rec in sessions.values()
            if rec["provider"] == provider and rec["recent"]
            and any(_same_tree(pane.path, cwd) for cwd in rec["cwds"])
        ]
        if found:
            candidates[pane.pane_id] = found
    if not candidates:
        return {}

    groups: dict[tuple[str, str], list] = {}
    for pane in panes:
        if pane.pane_id not in candidates:
            continue
        provider = pane_provider[pane.pane_id]
        groups.setdefault((provider, _norm_path(pane.path)), []).append(pane)

    links: dict[str, AgentLink] = {}
    for (provider, _folder), group in groups.items():
        if len(group) == 1:
            pane = group[0]
            rec = max(candidates[pane.pane_id],
                      key=lambda r: (r["last"], r["session_id"]))
            links[pane.pane_id] = AgentLink(
                provider=provider, session_id=rec["session_id"], name="",
                status="", confidence="probable", last_event_at=rec["last"])
            continue
        pool = {rec["session_id"]: rec
                for pane in group for rec in candidates[pane.pane_id]}
        resolved = _resolve_timed(group, pool, changed_at)
        for pane in group:
            sid = resolved.get(pane.pane_id)
            if not sid:
                continue
            rec = pool[sid]
            links[pane.pane_id] = AgentLink(
                provider=provider, session_id=sid, name="", status="",
                confidence="probable", last_event_at=rec["last"])
    return links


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


def _epoch_any(value) -> float | None:
    ts = _epoch(value)
    if ts is not None:
        return ts
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def user_messages_since(session_ids, db_path: Path | str,
                        since: float) -> list[dict]:
    """Read-only grouped query: ``event_type='user'`` rows after ``since``.

    Returns every raw user event (the caller filters human text and advances
    its per-session cursor). One query for all sessions.
    """
    ids = sorted({str(sid) for sid in session_ids or () if sid})
    if not ids:
        return []
    db = Path(db_path)
    if not db.exists():
        return []
    cutoff = datetime.fromtimestamp(
        max(0.0, float(since) - 1.0), tz=timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    conn = None
    rows: list[tuple] = []
    marks = ",".join("?" for _ in ids)
    try:
        conn = connect_ro(db)
        rows = conn.execute(
            f"""SELECT e.id, e.session_id, e.timestamp, e.summary,
                       e.tool_name, e.created_at, ec.full_text
                FROM events e
                LEFT JOIN event_content ec ON ec.event_id = e.id
                WHERE e.event_type = 'user'
                  AND e.session_id IN ({marks})
                  AND e.timestamp > ?
                ORDER BY e.timestamp, e.id""",
            (*ids, cutoff),
        ).fetchall()
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude leer mensajes de usuario de %s: %s", db, exc)
        return []
    finally:
        if conn is not None:
            conn.close()
    out: list[dict] = []
    for row in rows:
        ts = _epoch_any(row[2])
        if ts is None:
            ts = _epoch_any(row[5])
        if ts is None:
            continue
        out.append({
            "id": int(row[0]) if row[0] is not None else 0,
            "session_id": str(row[1] or ""),
            "ts": ts,
            "timestamp": str(row[2] or ""),
            "summary": str(row[3] or ""),
            "tool_name": str(row[4] or ""),
            "full_text": str(row[6] or ""),
        })
    return out


new_user_messages = user_messages_since


def last_agent_turns(session_ids, db_path: Path | str,
                     max_chars: int = 2000) -> dict[str, tuple[float, str]]:
    """Per session, the agent's last message when it came **after** the last
    user message: ``{session_id: (epoch, text)}`` (read-only, two queries for
    all sessions). Sessions whose last word is the user's are left out."""
    ids = sorted({str(sid) for sid in session_ids or () if sid})
    db = Path(db_path)
    if not ids or not db.exists():
        return {}
    marks = ",".join("?" for _ in ids)
    conn = None
    out: dict[str, tuple[float, str]] = {}
    try:
        conn = connect_ro(db)
        rows = conn.execute(
            f"""SELECT session_id,
                       MAX(CASE WHEN event_type = 'assistant' THEN id END),
                       MAX(CASE WHEN event_type <> 'assistant' THEN id END)
                FROM events
                WHERE session_id IN ({marks})
                  AND event_type IN ('assistant', 'user')
                GROUP BY session_id""", ids).fetchall()
        wanted = {int(a): str(sid) for sid, a, u in rows
                  if a is not None and (u is None or int(a) > int(u))}
        if wanted:
            id_marks = ",".join("?" for _ in wanted)
            for event_id, ts, summary, full_text in conn.execute(
                    f"""SELECT e.id, e.timestamp, e.summary, ec.full_text
                        FROM events e
                        LEFT JOIN event_content ec ON ec.event_id = e.id
                        WHERE e.id IN ({id_marks})""", list(wanted)):
                when = _epoch(ts)
                text = str(full_text or summary or "")
                if when is not None and text.strip():
                    out[wanted[int(event_id)]] = (when, text[-max_chars:])
    except (sqlite3.Error, OSError) as exc:
        log.debug("no pude leer los últimos turnos de %s: %s", db, exc)
        return {}
    finally:
        if conn is not None:
            conn.close()
    return out
