"""SQLite store for the tmux observer (``~/.moolmesh/tmux.db``).

Separate from events.db / workspace.db / github.db: this database holds only
the last snapshot of hosts and panes, LLM phrases, summaries and a compact
history of state/light changes. It never stores the captured screen.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import asdict
from pathlib import Path

from hub.log import get
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_RED, STATE_ACTIVE,
                            STATE_DEAD, STATE_STUCK, AgentLink, HostStatus,
                            PaneRaw, PaneView, Phrase, Signals)
from hub.tmux.redact import redact

log = get("tmux.store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hosts (
    host TEXT PRIMARY KEY,
    local INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL,
    scanned_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS panes (
    key TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    session TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    window_name TEXT NOT NULL,
    window_id TEXT NOT NULL,
    pane_id TEXT NOT NULL,
    pane_index INTEGER NOT NULL,
    pane_top INTEGER NOT NULL DEFAULT 0,
    pane_left INTEGER NOT NULL DEFAULT 0,
    pid INTEGER NOT NULL,
    command TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    active INTEGER NOT NULL,
    dead INTEGER NOT NULL,
    window_activity INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    state TEXT NOT NULL,
    light TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    changed_at REAL NOT NULL,
    project TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'otro',
    private INTEGER NOT NULL,
    agent_json TEXT,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phrases (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    light TEXT,
    reason TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    generated_at REAL NOT NULL,
    server TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    error TEXT NOT NULL,
    llm_category TEXT NOT NULL DEFAULT '',
    llm_category_cmd TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS summaries (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    generated_at REAL NOT NULL,
    server TEXT NOT NULL,
    error TEXT NOT NULL,
    bullets_json TEXT NOT NULL DEFAULT '[]',
    full_text TEXT NOT NULL DEFAULT '',
    pane_ids_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    key TEXT NOT NULL,
    state TEXT NOT NULL,
    light TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_ts ON history(ts);
CREATE TABLE IF NOT EXISTS tmux_seen (
    pane_key TEXT NOT NULL,
    finished_at REAL NOT NULL,
    seen_at REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (pane_key, finished_at)
);
CREATE TABLE IF NOT EXISTS tmux_review (
    pane_key TEXT PRIMARY KEY,
    finished_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tmux_muted (
    key TEXT PRIMARY KEY,
    muted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tmux_order (
    scope TEXT PRIMARY KEY,
    keys TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tmux_feed (
    ts REAL NOT NULL,
    pane_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    window_key TEXT NOT NULL,
    category TEXT NOT NULL,
    tmux_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tmux_feed_ts ON tmux_feed(ts);
"""


def _ensure_columns(conn: sqlite3.Connection, table: str,
                    columns: dict[str, str]) -> None:
    """Add the columns missing from ``table`` (idempotent; keeps rows)."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def default_db_path() -> Path:
    return Path.home() / ".moolmesh" / "tmux.db"


def _agent_to_json(agent: AgentLink | None) -> str | None:
    return json.dumps(asdict(agent)) if agent else None


def _agent_from_json(raw: str | None) -> AgentLink | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        log.debug("agent_json inválido: %s", exc)
        return None
    if not isinstance(data, dict):
        return None
    return AgentLink(
        provider=str(data.get("provider", "")),
        session_id=str(data.get("session_id", "")),
        name=str(data.get("name", "") or ""),
        status=str(data.get("status", "") or ""),
    )


def _reasons_from_json(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        log.debug("reasons_json inválido: %s", exc)
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data]


def _json_str_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        log.debug("lista JSON inválida: %s", exc)
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data]


def _phrase_from_row(row) -> Phrase:
    phrase = Phrase(
        text=redact(row["text"]),
        light=row["light"],
        reason=redact(row["reason"]),
        detail=redact(row["detail"]),
        generated_at=float(row["generated_at"]),
        server=row["server"],
        content_hash=row["content_hash"],
        error=redact(row["error"]),
    )
    phrase.llm_category = row["llm_category"]
    phrase.llm_category_cmd = row["llm_category_cmd"]
    return phrase


def _stored_attention(sig: Signals):
    """Reconstruct a PaneAttention from the stored signals of a sweep."""
    try:
        from hub.tmux.attention import (ACT_DEAD, ACT_IDLE, ACT_WORKING,
                                        ATT_NEEDS, ATT_NONE, ATT_REVIEW,
                                        PaneAttention)
    except ImportError:
        from types import SimpleNamespace as PaneAttention
        ACT_WORKING, ACT_IDLE, ACT_DEAD = "trabajando", "quieto", "muerto"
        ATT_NEEDS, ATT_REVIEW, ATT_NONE = ("te_necesita", "para_revisar", "nada")
    if sig.light == LIGHT_RED:
        attention = ATT_NEEDS
    elif sig.light == LIGHT_AMBER:
        attention = ATT_REVIEW
    else:
        attention = ATT_NONE
    if sig.state == STATE_DEAD:
        activity = ACT_DEAD
    elif sig.light == LIGHT_GREEN or (
            sig.state in (STATE_ACTIVE, STATE_STUCK)
            and sig.light == LIGHT_RED):
        activity = ACT_WORKING
    else:
        activity = ACT_IDLE
    if sig.reasons:
        reason = sig.reasons[0]
    elif attention == ATT_NEEDS:
        reason = "te necesita"
    elif attention == ATT_REVIEW:
        reason = "para revisar"
    elif activity == ACT_WORKING:
        reason = "trabajando"
    else:
        reason = ""
    return PaneAttention(
        activity=activity, attention=attention, light=sig.light,
        reason=redact(reason), finished_at=None, last_activity_at=None,
        seen=False)


class TmuxStore:
    """Thread-safe persistence of the tmux observer's snapshot and history."""

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate_columns()
            _ensure_columns(self._conn, "panes", {
                "pane_top": "INTEGER NOT NULL DEFAULT 0",
                "pane_left": "INTEGER NOT NULL DEFAULT 0",
            })
            self._conn.commit()
        # The LLM phrases describe what is on people's screens: owner-only.
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            log.warning("no pude restringir permisos de %s", self.db_path, exc_info=True)

    def _migrate_columns(self) -> None:
        self._add_column("panes", "location", "TEXT NOT NULL DEFAULT ''")
        self._add_column("panes", "category", "TEXT NOT NULL DEFAULT 'otro'")
        self._add_column("phrases", "detail", "TEXT NOT NULL DEFAULT ''")
        self._add_column("phrases", "llm_category", "TEXT NOT NULL DEFAULT ''")
        self._add_column("phrases", "llm_category_cmd",
                         "TEXT NOT NULL DEFAULT ''")
        self._add_column("summaries", "bullets_json",
                         "TEXT NOT NULL DEFAULT '[]'")
        self._add_column("summaries", "full_text",
                         "TEXT NOT NULL DEFAULT ''")
        self._add_column("summaries", "pane_ids_json",
                         "TEXT NOT NULL DEFAULT '[]'")
        self._add_column("summaries", "revision",
                         "INTEGER NOT NULL DEFAULT 0")

    def _add_column(self, table: str, column: str, definition: str) -> None:
        columns = {row[1] for row in
                   self._conn.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            self._conn.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def save_sweep(self, hosts: list[HostStatus],
                   panes: list[tuple[PaneRaw, Signals]], now: float) -> None:
        host_names = [h.host for h in hosts]
        with self._lock:
            prev: dict[str, tuple[str, str]] = {}
            if host_names:
                marks = ",".join("?" for _ in host_names)
                for row in self._conn.execute(
                        f"SELECT key, state, light FROM panes WHERE host IN ({marks})",
                        host_names):
                    prev[row["key"]] = (row["state"], row["light"])
            keep_keys = {raw.key for raw, _sig in panes}
            for hs in hosts:
                self._conn.execute(
                    """INSERT INTO hosts (host, local, status, error, scanned_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(host) DO UPDATE SET
                         local = excluded.local, status = excluded.status,
                         error = excluded.error, scanned_at = excluded.scanned_at""",
                    (hs.host, int(bool(hs.local)), hs.status, hs.error,
                     float(hs.scanned_at or now)))
                stale = [k for k in prev
                         if k.startswith(f"{hs.host}/") and k not in keep_keys]
                for key in stale:
                    self._conn.execute("DELETE FROM panes WHERE key = ?", (key,))
            for raw, sig in panes:
                reasons_json = json.dumps(sig.reasons, ensure_ascii=False)
                self._conn.execute(
                    """INSERT INTO panes (
                           key, host, session, window_index, window_name,
                           window_id, pane_id, pane_index, pane_top, pane_left,
                           pid, command, path, title, active, dead,
                           window_activity, width, height, state, light,
                           reasons_json, content_hash, changed_at, project,
                           location, category, private, agent_json, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                               ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET
                           host = excluded.host, session = excluded.session,
                           window_index = excluded.window_index,
                           window_name = excluded.window_name,
                           window_id = excluded.window_id,
                           pane_id = excluded.pane_id,
                           pane_index = excluded.pane_index,
                           pane_top = excluded.pane_top,
                           pane_left = excluded.pane_left,
                           pid = excluded.pid, command = excluded.command,
                           path = excluded.path, title = excluded.title,
                           active = excluded.active, dead = excluded.dead,
                           window_activity = excluded.window_activity,
                           width = excluded.width, height = excluded.height,
                           state = excluded.state, light = excluded.light,
                           reasons_json = excluded.reasons_json,
                           content_hash = excluded.content_hash,
                           changed_at = excluded.changed_at,
                           project = excluded.project,
                           location = excluded.location,
                           category = excluded.category,
                           private = excluded.private,
                           agent_json = excluded.agent_json,
                           updated_at = excluded.updated_at""",
                    (raw.key, raw.host, raw.session, int(raw.window_index),
                     raw.window_name, raw.window_id, raw.pane_id,
                     int(raw.pane_index), int(raw.pane_top), int(raw.pane_left),
                     int(raw.pid), raw.command, raw.path,
                     raw.title, int(bool(raw.active)), int(bool(raw.dead)),
                     int(raw.window_activity), int(raw.width), int(raw.height),
                     sig.state, sig.light, reasons_json, sig.content_hash,
                     float(sig.changed_at), sig.project, sig.location,
                     sig.category, int(bool(sig.private)),
                     _agent_to_json(sig.agent), float(now)))
                before = prev.get(raw.key)
                if before is None or before != (sig.state, sig.light):
                    self._conn.execute(
                        """INSERT INTO history (ts, key, state, light)
                           VALUES (?, ?, ?, ?)""",
                        (float(now), raw.key, sig.state, sig.light))
            self._conn.commit()

    def save_phrase(self, key: str, phrase: Phrase,
                    llm_category: str | None = None,
                    llm_category_cmd: str | None = None) -> None:
        if llm_category is None:
            llm_category = getattr(phrase, "llm_category", "")
        if llm_category_cmd is None:
            llm_category_cmd = getattr(phrase, "llm_category_cmd", "")
        with self._lock:
            self._conn.execute(
                """INSERT INTO phrases (
                       key, text, light, reason, detail, generated_at, server,
                       content_hash, error, llm_category, llm_category_cmd)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                       text = excluded.text, light = excluded.light,
                       reason = excluded.reason, detail = excluded.detail,
                       generated_at = excluded.generated_at,
                       server = excluded.server,
                       content_hash = excluded.content_hash,
                       error = excluded.error,
                       llm_category = excluded.llm_category,
                       llm_category_cmd = excluded.llm_category_cmd""",
                (key, redact(phrase.text), phrase.light,
                 redact(phrase.reason), redact(phrase.detail),
                 float(phrase.generated_at), phrase.server,
                 phrase.content_hash, redact(phrase.error),
                 str(llm_category or ""), str(llm_category_cmd or "")))
            self._conn.commit()

    def clear_llm_category(self, key: str) -> None:
        with self._lock:
            self._conn.execute(
                """UPDATE phrases
                   SET llm_category = '', llm_category_cmd = ''
                   WHERE key = ?""",
                (key,))
            self._conn.commit()

    def save_summary(self, key: str, phrase: Phrase) -> None:
        bullets = [redact(str(item)) for item in
                   (getattr(phrase, "bullets", None) or [])]
        pane_ids = [str(item) for item in
                    (getattr(phrase, "pane_ids", None) or [])]
        with self._lock:
            self._conn.execute(
                """INSERT INTO summaries (
                       key, text, generated_at, server, error,
                       bullets_json, full_text, pane_ids_json, revision)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                       text = excluded.text,
                       generated_at = excluded.generated_at,
                       server = excluded.server, error = excluded.error,
                       bullets_json = excluded.bullets_json,
                       full_text = excluded.full_text,
                       pane_ids_json = excluded.pane_ids_json,
                       revision = excluded.revision""",
                (key, redact(phrase.text), float(phrase.generated_at),
                 phrase.server, redact(phrase.error),
                 json.dumps(bullets, ensure_ascii=False),
                 redact(getattr(phrase, "full_text", "") or ""),
                 json.dumps(pane_ids, ensure_ascii=False),
                 int(getattr(phrase, "revision", 0) or 0)))
            self._conn.commit()

    def load_phrases(self) -> dict[str, Phrase]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM phrases").fetchall()
        return {row["key"]: _phrase_from_row(row) for row in rows}

    def load_summaries(self) -> dict[str, Phrase]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM summaries").fetchall()
        out: dict[str, Phrase] = {}
        for row in rows:
            bullets = _json_str_list(row["bullets_json"])
            pane_ids = _json_str_list(row["pane_ids_json"])
            out[row["key"]] = Phrase(
                text=row["text"],
                generated_at=float(row["generated_at"]),
                server=row["server"],
                error=row["error"],
                bullets=bullets,
                full_text=row["full_text"] or "",
                pane_ids=pane_ids,
                revision=int(row["revision"] or 0),
            )
        return out

    def load_views(self) -> tuple[list[HostStatus], list[PaneView]]:
        with self._lock:
            host_rows = self._conn.execute(
                "SELECT * FROM hosts ORDER BY host").fetchall()
            pane_rows = self._conn.execute(
                """SELECT * FROM panes
                   ORDER BY host, session, window_index, pane_index""").fetchall()
            phrase_rows = self._conn.execute("SELECT * FROM phrases").fetchall()
        hosts = [
            HostStatus(
                host=row["host"],
                local=bool(row["local"]),
                status=row["status"],
                error=row["error"],
                scanned_at=float(row["scanned_at"]),
            )
            for row in host_rows
        ]
        phrases = {row["key"]: _phrase_from_row(row) for row in phrase_rows}
        views: list[PaneView] = []
        for row in pane_rows:
            raw = PaneRaw(
                host=row["host"],
                session=row["session"],
                window_index=int(row["window_index"]),
                window_name=row["window_name"],
                window_id=row["window_id"],
                pane_id=row["pane_id"],
                pane_index=int(row["pane_index"]),
                pane_top=int(row["pane_top"]),
                pane_left=int(row["pane_left"]),
                pid=int(row["pid"]),
                command=row["command"],
                path=row["path"],
                title=row["title"],
                active=bool(row["active"]),
                dead=bool(row["dead"]),
                window_activity=int(row["window_activity"]),
                width=int(row["width"]),
                height=int(row["height"]),
                content="",
            )
            sig = Signals(
                state=row["state"],
                light=row["light"],
                reasons=_reasons_from_json(row["reasons_json"]),
                content_hash=row["content_hash"],
                changed_at=float(row["changed_at"]),
                project=row["project"],
                location=row["location"],
                category=row["category"],
                private=bool(row["private"]),
                agent=_agent_from_json(row["agent_json"]),
            )
            views.append(PaneView(raw=raw, signals=sig,
                                  phrase=phrases.get(row["key"]),
                                  attention=_stored_attention(sig)))
        return hosts, views

    def mark_seen(self, pane_key: str, finished_at: float, source: str,
                  now: float) -> None:
        """Record that ``finished_at`` of ``pane_key`` was seen."""
        with self._lock:
            self._conn.execute(
                """INSERT INTO tmux_seen
                       (pane_key, finished_at, seen_at, source)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(pane_key, finished_at) DO UPDATE SET
                       seen_at = excluded.seen_at, source = excluded.source""",
                (str(pane_key), float(finished_at), float(now), str(source)))
            self._conn.commit()

    def load_seen(self) -> dict[str, float]:
        """The latest ``finished_at`` seen per pane."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT pane_key, MAX(finished_at) AS finished_at
                   FROM tmux_seen GROUP BY pane_key""").fetchall()
        return {str(row["pane_key"]): float(row["finished_at"])
                for row in rows if row["finished_at"] is not None}

    def save_reviews(self, pending: dict[str, float]) -> None:
        """Replace the pending 'para revisar' set (pane key -> finished_at),
        so a restart does not lose them."""
        with self._lock:
            self._conn.execute("DELETE FROM tmux_review")
            self._conn.executemany(
                "INSERT INTO tmux_review (pane_key, finished_at) VALUES (?, ?)",
                [(str(k), float(v)) for k, v in pending.items()])
            self._conn.commit()

    def load_reviews(self) -> dict[str, float]:
        """The pending 'para revisar' set saved by the last sweep."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT pane_key, finished_at FROM tmux_review").fetchall()
        return {str(row["pane_key"]): float(row["finished_at"]) for row in rows}

    def prune_seen(self, now: float) -> int:
        """Drop tmux_seen rows seen more than two days ago."""
        cutoff = float(now) - 2 * 86400
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM tmux_seen WHERE seen_at < ?", (cutoff,))
            self._conn.commit()
        return cursor.rowcount

    def set_muted(self, key: str, muted: bool, now: float) -> None:
        with self._lock:
            if muted:
                self._conn.execute(
                    """INSERT INTO tmux_muted (key, muted_at)
                       VALUES (?, ?)
                       ON CONFLICT(key) DO UPDATE SET
                           muted_at = excluded.muted_at""",
                    (str(key), float(now)))
            else:
                self._conn.execute(
                    "DELETE FROM tmux_muted WHERE key = ?", (str(key),))
            self._conn.commit()

    def load_muted(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute("SELECT key FROM tmux_muted").fetchall()
        return {str(row["key"]) for row in rows}

    def save_order(self, scope: str, keys: list[str], now: float) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO tmux_order (scope, keys, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(scope) DO UPDATE SET
                       keys = excluded.keys,
                       updated_at = excluded.updated_at""",
                (str(scope), json.dumps(list(keys), ensure_ascii=False),
                 float(now)))
            self._conn.commit()

    def clear_order(self, scope: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM tmux_order WHERE scope = ?", (str(scope),))
            self._conn.commit()

    def load_orders(self) -> dict[str, list[str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT scope, keys FROM tmux_order").fetchall()
        orders: dict[str, list[str]] = {}
        for row in rows:
            try:
                data = json.loads(row["keys"])
            except (TypeError, ValueError) as exc:
                log.debug("tmux_order inválido para %s: %s", row["scope"], exc)
                continue
            if isinstance(data, list):
                orders[str(row["scope"])] = [str(item) for item in data]
        return orders

    def add_feed_event(self, ts: float, pane_key: str, kind: str, text: str,
                       window_key: str, category: str, tmux_id: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO tmux_feed
                       (ts, pane_key, kind, text, window_key, category,
                        tmux_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (float(ts), str(pane_key), str(kind), redact(str(text or "")),
                 str(window_key or ""), str(category or ""),
                 str(tmux_id or "")))
            self._conn.commit()

    def save_feed_event(self, *args, **kwargs) -> None:
        return self.add_feed_event(*args, **kwargs)

    def save_indication_event(self, pane_key: str, ts: float, text: str,
                              window_key: str, category: str, tmux_id: str,
                              collapse_window: float = 10.0) -> None:
        """Insert an indication, replacing one from the last 10 seconds."""
        threshold = float(ts) - float(collapse_window)
        with self._lock:
            self._conn.execute(
                """DELETE FROM tmux_feed
                   WHERE pane_key = ? AND kind = 'indicacion' AND ts >= ?""",
                (str(pane_key), threshold))
            self._conn.execute(
                """INSERT INTO tmux_feed
                       (ts, pane_key, kind, text, window_key, category,
                        tmux_id)
                   VALUES (?, ?, 'indicacion', ?, ?, ?, ?)""",
                (float(ts), str(pane_key), redact(str(text or "")),
                 str(window_key or ""), str(category or ""),
                 str(tmux_id or "")))
            self._conn.commit()

    def load_feed(self, since: float | None = None,
                  before: float | None = None,
                  limit: int | None = None) -> list[dict]:
        clauses = []
        params: list = []
        if since is not None:
            clauses.append("ts > ?")
            params.append(float(since))
        if before is not None:
            clauses.append("ts < ?")
            params.append(float(before))
        sql = ("SELECT ts, pane_key, kind, text, window_key, category, "
               "tmux_id FROM tmux_feed")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY ts"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [{
            "ts": float(row["ts"]),
            "pane_key": row["pane_key"],
            "kind": row["kind"],
            "text": redact(row["text"]),
            "window_key": row["window_key"],
            "category": row["category"],
            "tmux_id": row["tmux_id"],
        } for row in rows]

    def load_feed_phrase_times(self) -> dict[str, float]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT pane_key, MAX(ts) AS ts FROM tmux_feed
                   WHERE kind = 'frase' GROUP BY pane_key""").fetchall()
        return {str(row["pane_key"]): float(row["ts"])
                for row in rows if row["ts"] is not None}

    def prune(self, days: int, now: float) -> int:
        cutoff = float(now) - float(days) * 86400
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM history WHERE ts < ?", (cutoff,))
            self._conn.execute(
                "DELETE FROM tmux_feed WHERE ts < ?", (cutoff,))
            self._conn.commit()
        self.prune_seen(now)
        return cursor.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def load_history(self, since: float) -> list[tuple[float, str, str, str]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ts, key, state, light
                   FROM history
                   WHERE ts > ?
                   ORDER BY ts""",
                (float(since),),
            ).fetchall()
        return [
            (float(row["ts"]), row["key"], row["state"], row["light"])
            for row in rows
        ]
