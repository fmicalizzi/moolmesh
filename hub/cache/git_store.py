"""SQLite store para datos de Git y GitHub."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from hub.config import normalize_repo_kind
from hub.log import get as get_logger

_log = get_logger("GitStore")


def _to_local_naive(ts: str) -> str:
    """Convierte timestamp ISO 8601 con TZ a hora local naive.

    Necesario para que los digests agrupen por fecha de calendario local, no UTC.
    Ej: '2026-04-16T23:30:00+00:00' → '2026-04-16T20:30:00' (en UTC-3)
    """
    if not ts:
        return ts
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
        return ts
    except (ValueError, TypeError):
        return ts


# --- Migrations System ---
# Each migration is a tuple: (version, name, function)
# Function signature: fn(conn: sqlite3.Connection) -> int (rows modified)
_MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], int]]] = []


def _mig_1_normalize_timestamps(conn: sqlite3.Connection) -> int:
    """Migration 1: normaliza timestamps con timezone local a UTC."""
    updated = 0
    # Query corregida: excluye explícitamente los ya-normalizados (UTC)
    cursor = conn.execute(
        """SELECT id, timestamp FROM git_commits
           WHERE timestamp NOT LIKE '%+00:00'
             AND timestamp NOT LIKE '%Z'
             AND timestamp IS NOT NULL
             AND timestamp != ''"""
    )
    for row_id, ts in cursor.fetchall():
        try:
            if re.match(r'.+[-+]\d{2}:\d{2}$', ts):
                dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")
                new_ts = dt.astimezone(timezone.utc).isoformat()
                if new_ts != ts:  # Solo actualizar si realmente cambió
                    conn.execute(
                        "UPDATE git_commits SET timestamp = ? WHERE id = ?",
                        (new_ts, row_id)
                    )
                    updated += 1
        except (ValueError, TypeError):
            continue
    conn.commit()
    return updated


def _mig_2_extract_branches(conn: sqlite3.Connection) -> int:
    """Migration 2: extrae branch de merge commits sin branch asignado.

    Solo procesa commits con is_merge=1 para evitar falsos positivos en
    commits regulares que contengan la palabra "from" o "into".
    """
    rows = conn.execute(
        "SELECT id, message, is_merge FROM git_commits WHERE (branch = '' OR branch IS NULL)"
    ).fetchall()

    updated = 0
    for row_id, message, is_merge in rows:
        if not is_merge:
            continue  # Solo extraer de merge commits

        branch = None

        # Patrón 1: "Merge pull request #N from owner/branch-name"
        m = re.search(r"Merge pull request #\d+ from\s+\S+/(\S+)", message)
        if m:
            branch = m.group(1)

        # Patrón 2: "Merge branch 'name'" o 'Merge branch "name"'
        if not branch:
            m = re.search(r"Merge branch ['\"]([^'\"]+)['\"]", message)
            if m:
                branch = m.group(1)

        # Patrón 3: "Merge ... into branch-name" (último recurso, solo merge commits)
        if not branch:
            m = re.search(r"into (\S+)$", message)
            if m:
                branch = m.group(1)

        if branch:
            conn.execute(
                "UPDATE git_commits SET branch = ? WHERE id = ?",
                (branch, row_id)
            )
            updated += 1

    conn.commit()
    return updated


def _mig_3_utc_to_local(conn: sqlite3.Connection) -> int:
    """Migration 3: re-convierte timestamps UTC a hora local naive.

    Migration 1 normalizó a UTC, pero los digests agrupan por fecha de calendario
    local. Un commit a las 23:30 hora local quedaba almacenado como el día siguiente.
    """
    rows = conn.execute(
        "SELECT id, timestamp FROM git_commits WHERE timestamp LIKE '%+00:00' OR timestamp LIKE '%Z'"
    ).fetchall()

    if not rows:
        return 0

    updated = 0
    for row_id, ts in rows:
        try:
            local_naive = _to_local_naive(ts)
            if local_naive != ts:
                conn.execute(
                    "UPDATE git_commits SET timestamp = ? WHERE id = ?",
                    (local_naive, row_id)
                )
                updated += 1
        except (ValueError, TypeError):
            continue
    conn.commit()
    return updated


def _mig_4_repo_history_complete(conn: sqlite3.Connection) -> int:
    """Migration 4: marca por repo si su historia git está completa (#59).

    ``repo add --all`` / ``repo sync --all`` la marcan al ingerir el historial
    completo; donde está en 0, la UI rotula "desde <fecha del primer commit
    ingerido>" en vez de "all-time". Aditiva e idempotente (chequea la columna).
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
    if "history_complete" in cols:
        return 0
    conn.execute(
        "ALTER TABLE repos ADD COLUMN history_complete INTEGER NOT NULL DEFAULT 0"
    )
    conn.commit()
    return 1


def _mig_5_repo_github_sync(conn: sqlite3.Connection) -> int:
    """Migration 5: when the GitHub API (issues/PRs) last synced a repo (#76).

    ``last_fetch_at`` only covers ``git fetch``; the API sync — what feeds the
    portfolio outcome — had no durable record (``api_cache`` is unused and the
    harvester keeps its ETags in memory), so a frozen GitHub cache could not
    be detected. Additive and idempotent (checks the column).
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
    if "last_github_sync_at" in cols:
        return 0
    conn.execute("ALTER TABLE repos ADD COLUMN last_github_sync_at TEXT")
    conn.commit()
    return 1


# Per-PR stats (#80). Kept apart from ``github_issues`` (untouched): the
# issues poll rewrites those rows with INSERT OR REPLACE every cycle, so a
# column there would be wiped; a side table also keeps the hot issues query
# as it was. Closing references go to a child table, one row per closed
# issue, qualified by ``issue_repo`` ("owner/repo" as GitHub names it): a PR
# can close issues in other repos and two repos can share a number, and a row
# per reference is indexable from the issue side ("which PR closed x#5").
_PR_STATS_SCHEMA = """
CREATE TABLE IF NOT EXISTS github_pr_stats (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    pr_number INTEGER NOT NULL,
    additions INTEGER NOT NULL,
    deletions INTEGER NOT NULL,
    changed_files INTEGER NOT NULL,
    -- GitHub's updatedAt (UTC ISO) of the PR the stats describe: a PR whose
    -- updated_at still matches is not fetched again.
    pr_updated_at TEXT,
    -- Total closing references GitHub reports; > rows stored when truncated.
    closing_refs_total INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, pr_number)
);
CREATE TABLE IF NOT EXISTS github_pr_closing_refs (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    pr_number INTEGER NOT NULL,
    issue_repo TEXT NOT NULL,
    issue_number INTEGER NOT NULL,
    PRIMARY KEY (repo_id, pr_number, issue_repo, issue_number)
);
CREATE INDEX IF NOT EXISTS idx_pr_closing_refs_issue
    ON github_pr_closing_refs(issue_repo, issue_number);
"""


def _mig_6_pr_stats(conn: sqlite3.Connection) -> int:
    """Migration 6: per-PR +/-, changed files and closing references (#80).

    Additive: two new tables, no existing row is read or rewritten. Idempotent
    (``IF NOT EXISTS``); the same DDL also runs with ``_SCHEMA`` on open.
    """
    conn.executescript(_PR_STATS_SCHEMA)
    conn.commit()
    return 0


def _mig_7_repo_kind(conn: sqlite3.Connection) -> int:
    """Migration 7: per-repo kind, ``code`` or ``board`` (#93).

    A board repo is an issues-only backlog: the git harvester skips it and the
    portfolio does not read it as "0 entregado". Additive and idempotent
    (checks the column); every existing row keeps today's behaviour through
    the ``'code'`` default — no row is rewritten.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
    if "kind" in cols:
        return 0
    conn.execute("ALTER TABLE repos ADD COLUMN kind TEXT NOT NULL DEFAULT 'code'")
    conn.commit()
    return 1


def _mig_8_repo_github_id(conn: sqlite3.Connection) -> int:
    """Migration 8: the repo's numeric GitHub id (#94).

    ``owner/name`` changes on a transfer or a rename; the numeric id does not.
    The GitHub sync fills it (NULL until then) and, when the API answers with a
    new ``owner/name`` for a known id, updates that row instead of creating
    another one, so the issues/PRs series keeps its ``repo_id``. Additive and
    idempotent (checks the column; ``IF NOT EXISTS`` index); no row is
    rewritten.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
    changed = 0
    if "github_id" not in cols:
        conn.execute("ALTER TABLE repos ADD COLUMN github_id INTEGER")
        changed = 1
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_repos_github_id ON repos(github_id)")
    conn.commit()
    return changed


# Coordination data (E19 changes 1-3). Additive: one nullable column on
# github_project_items and five side tables. Existing readers (dashboard,
# MCP, snapshot export) keep the old columns and tables untouched.
COORDINATION_CONTRACT_VERSION = "1.1"

_COORDINATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS github_projects (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT '',
    number INTEGER,
    title TEXT NOT NULL DEFAULT '',
    synced_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, project_id)
);
CREATE INDEX IF NOT EXISTS idx_github_projects_owner_number
    ON github_projects(owner, number);

CREATE TABLE IF NOT EXISTS github_project_item_fields (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    field_name TEXT NOT NULL,
    field_type TEXT NOT NULL,
    value TEXT,
    date_value TEXT,
    number_value REAL,
    detail_json TEXT,
    PRIMARY KEY (repo_id, item_id, field_name),
    FOREIGN KEY (repo_id, item_id)
        REFERENCES github_project_items(repo_id, item_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_project_item_fields_item
    ON github_project_item_fields(repo_id, item_id);

CREATE TABLE IF NOT EXISTS github_references (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    source_number INTEGER NOT NULL,
    source_field TEXT NOT NULL,
    source_id TEXT NOT NULL DEFAULT '',
    ref_type TEXT NOT NULL,
    target_repo TEXT NOT NULL DEFAULT '',
    target_number INTEGER NOT NULL DEFAULT 0,
    target_code TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (repo_id, source_number, source_field, source_id,
                 ref_type, target_repo, target_number, target_code)
);
CREATE INDEX IF NOT EXISTS idx_github_refs_target
    ON github_references(repo_id, target_repo, target_number);

CREATE TABLE IF NOT EXISTS github_issue_events (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    item_number INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    field TEXT NOT NULL DEFAULT '',
    old_value TEXT,
    new_value TEXT,
    actor TEXT,
    occurred_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, item_number, event_id)
);
CREATE INDEX IF NOT EXISTS idx_issue_events_item
    ON github_issue_events(repo_id, item_number, occurred_at);

CREATE TABLE IF NOT EXISTS github_issue_event_sync (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    item_number INTEGER NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, item_number)
);
"""


def _mig_9_coordination(conn: sqlite3.Connection) -> int:
    """Migration 9: full boards, references and status history (E19).

    Additive and idempotent: one nullable column (``project_id``) on
    ``github_project_items`` plus five new tables (projects, project item
    fields, references, issue events, timeline sync marker). No existing
    column is dropped or renamed and no existing row is rewritten.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(github_project_items)")}
    changed = 0
    if "project_id" not in cols:
        conn.execute("ALTER TABLE github_project_items ADD COLUMN project_id TEXT")
        changed += 1
    conn.executescript(_COORDINATION_SCHEMA)
    conn.commit()
    return changed


_HIERARCHY_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS github_issue_hierarchy_sync (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    item_number INTEGER NOT NULL,
    synced_updated_at TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, item_number)
);
"""


def _mig_10_coordination_sync(conn: sqlite3.Connection) -> int:
    """Migration 10: per-element hierarchy marker and timeline gone status.

    Additive and idempotent: one new table (``github_issue_hierarchy_sync``)
    and one nullable/default column (``status`` on
    ``github_issue_event_sync``, existing rows keep ``synced``). No existing
    column is dropped or renamed and no existing row is rewritten.
    """
    conn.executescript(_HIERARCHY_SYNC_SCHEMA)
    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_issue_event_sync)")}
    changed = 0
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE github_issue_event_sync"
            " ADD COLUMN status TEXT NOT NULL DEFAULT 'synced'")
        changed += 1
    conn.commit()
    return changed


def _mig_11_gone_context(conn: sqlite3.Connection) -> int:
    """Migration 11: gone reason/date and hierarchy processing reason.

    Additive and idempotent: ``gone_reason`` and ``gone_at`` on
    ``github_issue_event_sync`` (why and when an element was marked gone) and
    ``reason`` on ``github_issue_hierarchy_sync`` (empty when read, e.g.
    ``not_found`` when GitHub did not return the issue). No existing column or
    row is rewritten.
    """
    changed = 0
    event_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_issue_event_sync)")}
    if "gone_reason" not in event_cols:
        conn.execute(
            "ALTER TABLE github_issue_event_sync ADD COLUMN gone_reason TEXT")
        changed += 1
    if "gone_at" not in event_cols:
        conn.execute(
            "ALTER TABLE github_issue_event_sync ADD COLUMN gone_at TEXT")
        changed += 1
    hierarchy_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_issue_hierarchy_sync)")}
    if "reason" not in hierarchy_cols:
        conn.execute(
            "ALTER TABLE github_issue_hierarchy_sync ADD COLUMN reason TEXT")
        changed += 1
    conn.commit()
    return changed


def _mig_12_coordination_history(conn: sqlite3.Connection) -> int:
    """Migration 12: card content repo, event project/source and status marker.

    Additive and idempotent: ``content_repo`` on ``github_project_items`` (the
    owner/repo of a card's issue/PR content), ``project_id`` and ``source`` on
    ``github_issue_events`` (board project and provenance: ``timeline``,
    ``graphql`` or ``diff``; existing rows default to ``timeline``/empty), and
    ``status_fetched_at`` on ``github_issue_event_sync`` (the GraphQL Project
    status-history marker; existing sync rows keep NULL so the status backfill
    picks up elements whose REST timeline was already read). No existing
    column is dropped or renamed, no existing row is rewritten.
    """
    changed = 0
    item_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_project_items)")}
    if "content_repo" not in item_cols:
        conn.execute(
            "ALTER TABLE github_project_items ADD COLUMN content_repo"
            " TEXT NOT NULL DEFAULT ''")
        changed += 1
    event_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_issue_events)")}
    if "project_id" not in event_cols:
        conn.execute(
            "ALTER TABLE github_issue_events ADD COLUMN project_id"
            " TEXT NOT NULL DEFAULT ''")
        changed += 1
    if "source" not in event_cols:
        conn.execute(
            "ALTER TABLE github_issue_events ADD COLUMN source"
            " TEXT NOT NULL DEFAULT 'timeline'")
        changed += 1
    sync_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_issue_event_sync)")}
    if "status_fetched_at" not in sync_cols:
        conn.execute(
            "ALTER TABLE github_issue_event_sync"
            " ADD COLUMN status_fetched_at TEXT")
        changed += 1
    conn.commit()
    return changed


def _mig_13_project_read_errors(conn: sqlite3.Connection) -> int:
    """Migration 13: board read failure state on ``github_projects``.

    Additive and idempotent: ``read_failures`` (consecutive failed card
    reads), ``last_read_error`` (short reason), ``last_failure_at`` and
    ``last_read_ok_at``. Successful reads reset the counter and error; the
    previous cards are kept on failure. No existing column or row is
    rewritten.
    """
    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_projects)")}
    changed = 0
    if "read_failures" not in cols:
        conn.execute(
            "ALTER TABLE github_projects ADD COLUMN read_failures"
            " INTEGER NOT NULL DEFAULT 0")
        changed += 1
    if "last_read_error" not in cols:
        conn.execute(
            "ALTER TABLE github_projects ADD COLUMN last_read_error"
            " TEXT NOT NULL DEFAULT ''")
        changed += 1
    if "last_failure_at" not in cols:
        conn.execute(
            "ALTER TABLE github_projects ADD COLUMN last_failure_at TEXT")
        changed += 1
    if "last_read_ok_at" not in cols:
        conn.execute(
            "ALTER TABLE github_projects ADD COLUMN last_read_ok_at TEXT")
        changed += 1
    conn.commit()
    return changed


def _mig_14_project_updated_at(conn: sqlite3.Connection) -> int:
    """Migration 14: last board ``updatedAt`` seen on a full card read.

    Additive and idempotent: one nullable column (``project_updated_at``) on
    ``github_projects``. The Projects poll compares its batched
    ``ProjectV2.updatedAt`` check against it to skip paginating the cards when
    nothing changed; NULL forces a full read. No existing column or row is
    rewritten.
    """
    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(github_projects)")}
    changed = 0
    if "project_updated_at" not in cols:
        conn.execute(
            "ALTER TABLE github_projects ADD COLUMN project_updated_at TEXT")
        changed += 1
    conn.commit()
    return changed


# Register migrations
_MIGRATIONS = [
    (1, "normalize_timestamps", _mig_1_normalize_timestamps),
    (2, "extract_branches", _mig_2_extract_branches),
    (3, "utc_to_local", _mig_3_utc_to_local),
    (4, "repo_history_complete", _mig_4_repo_history_complete),
    (5, "repo_github_sync", _mig_5_repo_github_sync),
    (6, "pr_stats", _mig_6_pr_stats),
    (7, "repo_kind", _mig_7_repo_kind),
    (8, "repo_github_id", _mig_8_repo_github_id),
    (9, "coordination", _mig_9_coordination),
    (10, "coordination_sync", _mig_10_coordination_sync),
    (11, "gone_context", _mig_11_gone_context),
    (12, "coordination_history", _mig_12_coordination_history),
    (13, "project_read_errors", _mig_13_project_read_errors),
    (14, "project_updated_at", _mig_14_project_updated_at),
]


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Aplica migrations pendientes. Cada migration corre exactamente una vez."""
    # Crear tabla de control si no existe
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
    """)
    conn.commit()

    # Obtener versiones ya aplicadas
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}

    if all(version in applied for version, _n, _f in _MIGRATIONS):
        return
    from hub.log import migration_logging
    with migration_logging(conn):
        for version, name, fn in _MIGRATIONS:
            if version not in applied:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                    (version, name, datetime.now(timezone.utc).isoformat())
                )
                conn.commit()
                _log.info("Migration %d aplicada: %s", version, name)


_SCHEMA = """
-- Repos registrados
CREATE TABLE IF NOT EXISTS repos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    remote_url TEXT NOT NULL,
    owner TEXT NOT NULL,
    repo_name TEXT NOT NULL,
    added_at TEXT NOT NULL,
    last_fetch_at TEXT,
    -- 1 = se ingirió el historial git completo (``repo add/sync --all``);
    -- 0 = parcial (la UI rotula "desde <fecha>", #59). Migración 4 la agrega
    -- a DBs previas.
    history_complete INTEGER NOT NULL DEFAULT 0,
    -- Último sync exitoso de la API de GitHub (issues/PRs, 200 o 304), UTC
    -- ISO. NULL = nunca (sin token o github deshabilitado). Migración 5 (#76).
    last_github_sync_at TEXT,
    kind TEXT NOT NULL DEFAULT 'code',  -- 'code' | 'board' | 'remote' (#93/#94, mig. 7)
    github_id INTEGER  -- id numérico del repo en GitHub (#94, migración 8)
);

-- Refs snapshot (para detectar nuevos commits)
CREATE TABLE IF NOT EXISTS git_refs (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    ref_name TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, ref_name)
);

-- Commits
CREATE TABLE IF NOT EXISTS git_commits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    sha TEXT NOT NULL,
    author_name TEXT NOT NULL,
    author_email TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    message TEXT NOT NULL,
    is_merge INTEGER NOT NULL DEFAULT 0,
    branch TEXT,
    files_changed INTEGER DEFAULT 0,
    insertions INTEGER DEFAULT 0,
    deletions INTEGER DEFAULT 0,
    issue_refs TEXT,
    co_authors TEXT,
    ai_assisted INTEGER DEFAULT 0,
    session_id TEXT,
    UNIQUE(repo_id, sha)
);
CREATE INDEX IF NOT EXISTS idx_commits_repo_ts ON git_commits(repo_id, timestamp);

-- Archivos por commit
CREATE TABLE IF NOT EXISTS commit_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    commit_id INTEGER NOT NULL REFERENCES git_commits(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    insertions INTEGER DEFAULT 0,
    deletions INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_commit_files_path ON commit_files(file_path);

-- GitHub Issues + PRs
CREATE TABLE IF NOT EXISTS github_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    state TEXT NOT NULL,
    author TEXT,
    assignees TEXT,
    labels TEXT,
    milestone_number INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    body TEXT,
    is_pull_request INTEGER DEFAULT 0,
    pr_state TEXT,
    pr_base_branch TEXT,
    pr_head_branch TEXT,
    pr_merged_at TEXT,
    pr_review_decision TEXT,
    etag TEXT,
    UNIQUE(repo_id, number)
);

-- Milestones
CREATE TABLE IF NOT EXISTS github_milestones (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    state TEXT NOT NULL,
    due_on TEXT,
    open_issues INTEGER DEFAULT 0,
    closed_issues INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, number)
);

-- Project v2 items
CREATE TABLE IF NOT EXISTS github_project_items (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    project_title TEXT NOT NULL,
    content_type TEXT NOT NULL,
    content_number INTEGER,
    title TEXT,
    status TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, item_id)
);

-- Digests cacheados
CREATE TABLE IF NOT EXISTS daily_digests (
    repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    period TEXT NOT NULL DEFAULT 'daily',
    digest_level INTEGER NOT NULL,
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, date, period, digest_level)
);

-- Cache de ETags para API
CREATE TABLE IF NOT EXISTS api_cache (
    url TEXT PRIMARY KEY,
    etag TEXT,
    last_modified TEXT,
    updated_at TEXT NOT NULL
);
"""


class GitStore:
    """Thread-safe SQLite persistence for Git and GitHub data."""

    DEFAULT_DB_PATH = Path.home() / ".moolmesh" / "github.db"

    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or self.DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA foreign_keys = ON")        # Enable cascade delete
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA mmap_size=268435456")   # 256MB — zero-copy reads
        self._conn.execute("PRAGMA temp_store=MEMORY")       # sorts in RAM
        self._conn.execute("PRAGMA cache_size=-65536")        # 64MB page cache
        self._conn.execute("PRAGMA busy_timeout=5000")        # 5s wait on lock contention
        self._lock = threading.Lock()

        self._conn.executescript(_SCHEMA)
        self._conn.executescript(_PR_STATS_SCHEMA)
        self._conn.executescript(_COORDINATION_SCHEMA)
        self._conn.commit()

        # Run migrations versionadas (solo las pendientes)
        try:
            _apply_migrations(self._conn)
        except Exception:
            _log.error("Error aplicando migrations — DB sigue funcionando pero puede estar desactualizada", exc_info=True)

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        """Return the shared connection. Callers MUST hold self._lock."""
        return self._conn

    # --- Repos ---

    def register_repo(self, config) -> int:
        """UPSERT en repos. Retorna repo_id.

        UPSERT (nunca REPLACE): re-registrar el mismo path NO debe resetear
        ``history_complete`` — el flag es un hecho durable del repo (#59).
        """
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """INSERT INTO repos
                       (path, remote_url, owner, repo_name, added_at, last_fetch_at,
                        kind)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET
                       remote_url = excluded.remote_url,
                       owner = excluded.owner,
                       repo_name = excluded.repo_name,
                       added_at = excluded.added_at,
                       kind = excluded.kind""",
                (config.path, config.remote_url, config.owner, config.repo,
                 config.added_at, None, normalize_repo_kind(
                     getattr(config, "kind", "code")))
            )
            row = conn.execute(
                "SELECT id FROM repos WHERE path = ?", (config.path,)
            ).fetchone()
            conn.commit()
            return int(row[0]) if row else 0

    def get_repo_by_github_id(self, github_id: int) -> dict | None:
        """The ``repos`` row holding this numeric GitHub id, or ``None`` (#94)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT id, path, owner, repo_name, kind FROM repos"
                " WHERE github_id = ? ORDER BY id LIMIT 1", (int(github_id),)
            ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "path": row[1], "owner": row[2],
                "repo_name": row[3], "kind": row[4] or "code"}

    def get_github_id(self, repo_id: int) -> int | None:
        """The repo's stored numeric GitHub id (NULL until the first sync)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT github_id FROM repos WHERE id = ?", (repo_id,)
            ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def set_github_identity(self, repo_id: int, github_id: int, owner: str,
                            repo_name: str, path: str | None = None) -> None:
        """Record the repo's GitHub id and its current ``owner/name`` (#94).

        A transfer/rename updates THIS row (same ``repo_id``), so every issue,
        PR and commit stays attached. ``path`` re-keys a clone-less repo whose
        key embeds ``owner/name``; a code repo keeps its filesystem path.
        """
        with self._lock:
            conn = self._get_conn()
            sets = ["github_id = ?", "owner = ?", "repo_name = ?",
                    "remote_url = ?"]
            params: list[Any] = [int(github_id), owner, repo_name,
                                 f"github.com/{owner}/{repo_name}"]
            if path:
                sets.append("path = ?")
                params.append(path)
            params.append(repo_id)
            conn.execute(
                f"UPDATE repos SET {', '.join(sets)} WHERE id = ?", params)
            conn.commit()

    def sync_repo_kinds(self, repos) -> int:
        """Mirror each config repo's ``kind`` onto its ``repos`` row (#93).

        ``config.toml`` is where the owner sets ``kind``; the harvesters and
        the read side read it from github.db. Only rows whose kind differs are
        updated. Returns the number of rows changed.
        """
        changed = 0
        with self._lock:
            conn = self._get_conn()
            for r in repos:
                kind = normalize_repo_kind(getattr(r, "kind", "code"))
                cur = conn.execute(
                    "UPDATE repos SET kind = ? WHERE path = ? AND kind != ?",
                    (kind, r.path, kind))
                changed += cur.rowcount
            conn.commit()
        return changed

    def mark_history_complete(self, repo_id: int) -> None:
        """Marca el repo como de historial COMPLETO (#59).

        Se llama sólo cuando la ingesta corrió sin acotar (``--all``) y git
        respondió; es aditivo y no toca commits/refs.
        """
        with self._lock:
            self._get_conn().execute(
                "UPDATE repos SET history_complete = 1 WHERE id = ?", (repo_id,)
            )
            self._get_conn().commit()

    def is_history_complete(self, repo_id: int) -> bool:
        """True si el historial del repo se ingirió completo (``--all``)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT history_complete FROM repos WHERE id = ?", (repo_id,)
            ).fetchone()
        return bool(row and row[0])

    def get_repo_id(self, path: str) -> int | None:
        """SELECT id FROM repos WHERE path = ?"""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT id FROM repos WHERE path = ?",
                (path,)
            ).fetchone()
        return row[0] if row else None

    def list_repos(self) -> list[dict]:
        """SELECT * FROM repos. Retorna list de dicts."""
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT id, path, remote_url, owner, repo_name, added_at,"
                " last_fetch_at, history_complete, kind, github_id FROM repos"
            ).fetchall()
        
        return [
            {
                "id": r[0],
                "path": r[1],
                "remote_url": r[2],
                "owner": r[3],
                "repo_name": r[4],
                "added_at": r[5],
                "last_fetch_at": r[6],
                "history_complete": bool(r[7]),
                "kind": r[8] or "code",
                "github_id": r[9],
            }
            for r in rows
        ]

    def remove_repo(self, path: str) -> bool:
        """DELETE FROM repos WHERE path = ?. Cascade a tablas dependientes."""
        with self._lock:
            conn = self._get_conn()
            cursor = conn.execute("DELETE FROM repos WHERE path = ?", (path,))
            conn.commit()
            return cursor.rowcount > 0

    def update_last_fetch(self, repo_id: int) -> None:
        """UPDATE repos SET last_fetch_at = ? WHERE id = ?"""
        from datetime import datetime, timezone
        
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._get_conn().execute(
                "UPDATE repos SET last_fetch_at = ? WHERE id = ?",
                (now, repo_id)
            )
            self._get_conn().commit()

    def mark_github_sync(self, repo_id: int) -> None:
        """Record a successful GitHub API sync of the repo's issues/PRs (#76)."""
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._get_conn().execute(
                "UPDATE repos SET last_github_sync_at = ? WHERE id = ?",
                (now, repo_id)
            )
            self._get_conn().commit()

    # --- Git Refs ---

    def get_refs(self, repo_id: int) -> dict[str, str]:
        """SELECT ref_name, commit_sha FROM git_refs WHERE repo_id = ?
        Retorna {ref_name: sha}."""
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT ref_name, commit_sha FROM git_refs WHERE repo_id = ?",
                (repo_id,)
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def update_refs(self, repo_id: int, refs: dict[str, str]) -> None:
        """INSERT OR REPLACE en git_refs para cada ref."""
        from datetime import datetime, timezone
        
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            for ref_name, commit_sha in refs.items():
                conn.execute(
                    """INSERT OR REPLACE INTO git_refs
                       (repo_id, ref_name, commit_sha, updated_at)
                       VALUES (?, ?, ?, ?)""",
                    (repo_id, ref_name, commit_sha, now)
                )
            conn.commit()

    # --- Commits ---

    def store_commits(self, repo_id: int, commits: list[dict]) -> int:
        """INSERT OR IGNORE (dedup por UNIQUE repo_id+sha).
        Incluye insert en commit_files para cada archivo.
        Retorna número de commits nuevos insertados."""
        
        if not commits:
            return 0
        
        inserted_count = 0
        
        with self._lock:
            conn = self._get_conn()
            
            for commit in commits:
                # Serialize list fields
                issue_refs = json.dumps(commit.get("issue_refs", [])) if commit.get("issue_refs") else None
                co_authors = json.dumps(commit.get("co_authors", [])) if commit.get("co_authors") else None
                
                # Calculate file stats from files list if provided
                files = commit.get("files", [])
                if files:
                    files_changed = len(files)
                    insertions = sum(f.get("insertions", 0) for f in files)
                    deletions = sum(f.get("deletions", 0) for f in files)
                else:
                    files_changed = commit.get("files_changed", 0)
                    insertions = commit.get("insertions", 0)
                    deletions = commit.get("deletions", 0)
                
                cursor = conn.execute(
                    """INSERT OR IGNORE INTO git_commits
                       (repo_id, sha, author_name, author_email, timestamp, message,
                        is_merge, branch, files_changed, insertions, deletions,
                        issue_refs, co_authors, ai_assisted, session_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        repo_id,
                        commit["sha"],
                        commit["author_name"],
                        commit["author_email"],
                        commit["timestamp"],
                        commit["message"],
                        1 if commit.get("is_merge") else 0,
                        commit.get("branch", ""),
                        files_changed,
                        insertions,
                        deletions,
                        issue_refs,
                        co_authors,
                        1 if commit.get("ai_assisted") else 0,
                        commit.get("session_id"),
                    )
                )
                
                if cursor.rowcount > 0:
                    inserted_count += 1
                    commit_id = cursor.lastrowid
                    
                    # Insert files
                    for file_info in commit.get("files", []):
                        conn.execute(
                            """INSERT INTO commit_files
                               (commit_id, file_path, insertions, deletions)
                               VALUES (?, ?, ?, ?)""",
                            (
                                commit_id,
                                file_info["file_path"],
                                file_info.get("insertions", 0),
                                file_info.get("deletions", 0),
                            )
                        )
            
            conn.commit()
        
        return inserted_count

    def get_commits(self, repo_id: int, since: str | None = None,
                    until: str | None = None, limit: int = 100) -> list[dict]:
        """SELECT con filtros opcionales. ORDER BY timestamp DESC."""
        where_parts = ["repo_id = ?"]
        params: list[Any] = [repo_id]
        
        if since:
            where_parts.append("timestamp >= ?")
            params.append(since)
        if until:
            where_parts.append("timestamp <= ?")
            params.append(until)
        
        where = " AND ".join(where_parts)
        params.append(limit)
        
        with self._lock:
            rows = self._get_conn().execute(
                f"""SELECT sha, author_name, author_email, timestamp, message,
                           is_merge, branch, files_changed, insertions, deletions,
                           issue_refs, co_authors, ai_assisted, session_id
                    FROM git_commits WHERE {where}
                    ORDER BY timestamp DESC LIMIT ?""",
                params
            ).fetchall()
        
        commits = []
        for r in rows:
            commit = {
                "sha": r[0],
                "author_name": r[1],
                "author_email": r[2],
                "timestamp": r[3],
                "message": r[4],
                "is_merge": bool(r[5]),
                "branch": r[6],
                "files_changed": r[7],
                "insertions": r[8],
                "deletions": r[9],
                "issue_refs": json.loads(r[10]) if r[10] else [],
                "co_authors": json.loads(r[11]) if r[11] else [],
                "ai_assisted": bool(r[12]),
                "session_id": r[13],
            }
            commits.append(commit)
        
        return commits

    def update_commit_correlations(self, repo_id: int, sha: str, ai_assisted: bool, session_id: str | None = None) -> bool:
        """UPDATE ai_assisted y session_id para un commit específico.
        Retorna True si se actualizó alguna fila.
        """
        with self._lock:
            conn = self._get_conn()
            cursor = conn.execute(
                """UPDATE git_commits
                   SET ai_assisted = ?, session_id = ?
                   WHERE repo_id = ? AND sha = ?""",
                (1 if ai_assisted else 0, session_id, repo_id, sha)
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_author_stats(self, repo_id: int, since: str | None = None,
                         until: str | None = None) -> list[dict]:
        """GROUP BY author_name con COUNT, SUM(insertions), SUM(deletions).
        ORDER BY commits DESC."""
        where = "repo_id = ?"
        params: list[Any] = [repo_id]

        if since:
            where += " AND timestamp >= ?"
            params.append(since)
        if until:
            where += " AND timestamp <= ?"
            params.append(until)

        with self._lock:
            rows = self._get_conn().execute(
                f"""SELECT author_name, COUNT(*) as commits,
                           SUM(insertions) as total_insertions,
                           SUM(deletions) as total_deletions
                    FROM git_commits WHERE {where}
                    GROUP BY author_name
                    ORDER BY commits DESC""",
                params
            ).fetchall()

        return [
            {
                "author_name": r[0],
                "commits": r[1],
                "insertions": r[2] or 0,
                "deletions": r[3] or 0,
            }
            for r in rows
        ]

    def get_hot_files(self, repo_id: int, since: str | None = None,
                      until: str | None = None, limit: int = 20) -> list[dict]:
        """JOIN git_commits + commit_files. GROUP BY file_path.
        COUNT(*) as changes, SUM(insertions), SUM(deletions).
        ORDER BY changes DESC."""
        where = "c.repo_id = ?"
        params: list[Any] = [repo_id]

        if since:
            where += " AND c.timestamp >= ?"
            params.append(since)
        if until:
            where += " AND c.timestamp <= ?"
            params.append(until)

        params.append(limit)

        with self._lock:
            rows = self._get_conn().execute(
                f"""SELECT f.file_path, COUNT(*) as changes,
                           SUM(f.insertions) as total_insertions,
                           SUM(f.deletions) as total_deletions
                    FROM commit_files f
                    JOIN git_commits c ON f.commit_id = c.id
                    WHERE {where}
                    GROUP BY f.file_path
                    ORDER BY changes DESC
                    LIMIT ?""",
                params
            ).fetchall()

        return [
            {
                "file_path": r[0],
                "changes": r[1],
                "insertions": r[2] or 0,
                "deletions": r[3] or 0,
            }
            for r in rows
        ]

    def count_commits(self, repo_id: int, since: str | None = None,
                      until: str | None = None) -> int:
        """SELECT COUNT(*) con filtros."""
        where_parts = ["repo_id = ?"]
        params: list[Any] = [repo_id]

        if since:
            where_parts.append("timestamp >= ?")
            params.append(since)
        if until:
            where_parts.append("timestamp <= ?")
            params.append(until)

        where = " AND ".join(where_parts)

        with self._lock:
            row = self._get_conn().execute(
                f"SELECT COUNT(*) FROM git_commits WHERE {where}",
                params
            ).fetchone()

        return row[0] if row else 0

    def get_branch_stats(self, repo_id: int, since: str | None = None,
                         until: str | None = None) -> list[dict]:
        """GROUP BY branch con COUNT de commits.
        Solo branches no vacías. ORDER BY commits DESC."""
        where = "repo_id = ? AND branch IS NOT NULL AND branch != ''"
        params: list[Any] = [repo_id]

        if since:
            where += " AND timestamp >= ?"
            params.append(since)
        if until:
            where += " AND timestamp <= ?"
            params.append(until)

        with self._lock:
            rows = self._get_conn().execute(
                f"""SELECT branch, COUNT(*) as commits
                    FROM git_commits WHERE {where}
                    GROUP BY branch
                    ORDER BY commits DESC
                    LIMIT 10""",
                params
            ).fetchall()

        return [
            {"name": r[0], "commits": r[1]}
            for r in rows
        ]

    # --- GitHub ---

    def upsert_issues(self, repo_id: int, issues: list[dict]) -> None:
        """INSERT OR REPLACE en github_issues."""
        with self._lock:
            conn = self._get_conn()
            for issue in issues:
                conn.execute(
                    """INSERT OR REPLACE INTO github_issues
                       (repo_id, number, title, state, author, assignees, labels,
                        milestone_number, created_at, updated_at, closed_at, body,
                        is_pull_request, pr_state, pr_base_branch, pr_head_branch,
                        pr_merged_at, pr_review_decision)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repo_id, issue["number"], issue["title"], issue["state"],
                     issue.get("author"), issue.get("assignees"), issue.get("labels"),
                     issue.get("milestone_number"),
                     _to_local_naive(issue["created_at"]),
                     _to_local_naive(issue["updated_at"]),
                     _to_local_naive(issue.get("closed_at") or "") or None,
                     issue.get("body"),
                     issue.get("is_pull_request", 0), issue.get("pr_state"),
                     issue.get("pr_base_branch"), issue.get("pr_head_branch"),
                     _to_local_naive(issue.get("pr_merged_at") or "") or None,
                     issue.get("pr_review_decision"))
                )
            conn.commit()

    def upsert_milestones(self, repo_id: int, milestones: list[dict]) -> None:
        """INSERT OR REPLACE en github_milestones."""
        with self._lock:
            conn = self._get_conn()
            for m in milestones:
                conn.execute(
                    """INSERT OR REPLACE INTO github_milestones
                       (repo_id, number, title, state, due_on, open_issues, closed_issues, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repo_id, m["number"], m["title"], m["state"],
                     m.get("due_on"), m.get("open_issues", 0), m.get("closed_issues", 0),
                     _to_local_naive(m.get("updated_at") or ""))
                )
            conn.commit()

    # Two copies of the same project (linked to several repos) or a late
    # timeline read must not count the same option-field change twice.
    DIFF_DEDUPE_WINDOW_SECONDS = 3600.0

    def get_project_home(self, project_id: str) -> int | None:
        """Repo that owns a project's diff events (lowest linked repo id).

        ``None`` when the project has no ``github_projects`` row yet (first
        read, or a caller that did not store projects): that read is home.
        """
        with self._lock:
            row = self._get_conn().execute(
                "SELECT MIN(repo_id) FROM github_projects WHERE project_id = ?",
                (str(project_id),)).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    @staticmethod
    def _seconds_between(a: Any, b: Any) -> float | None:
        try:
            da = datetime.fromisoformat(str(a))
            db = datetime.fromisoformat(str(b))
        except (TypeError, ValueError):
            return None
        return abs((da - db).total_seconds())

    def _has_recent_status_event(self, conn: sqlite3.Connection, *,
                                 repo_id: int, item_number: int, field: str,
                                 old_value: Any, new_value: Any,
                                 project_id: str, occurred_at: str) -> bool:
        project_sql = (" AND (project_id = ? OR project_id = '')"
                       if project_id else "")
        params: list[Any] = [repo_id, int(item_number), field,
                             old_value or "", new_value or ""]
        if project_id:
            params.append(project_id)
        rows = conn.execute(
            """SELECT occurred_at FROM github_issue_events
               WHERE repo_id = ? AND item_number = ?
                 AND event_type = 'status_changed' AND field = ?
                 AND COALESCE(old_value, '') = ?
                 AND COALESCE(new_value, '') = ?"""
            + project_sql, params).fetchall()
        for (ts,) in rows:
            delta = self._seconds_between(ts, occurred_at)
            if delta is not None and delta <= self.DIFF_DEDUPE_WINDOW_SECONDS:
                return True
        return False

    def _drop_matching_diff_events(self, conn: sqlite3.Connection, *,
                                   repo_id: int, item_number: int,
                                   field: str, old_value: Any,
                                   new_value: Any, project_id: str,
                                   occurred_at: str) -> int:
        project_sql = (" AND (project_id = ? OR project_id = '')"
                       if project_id else "")
        params: list[Any] = [repo_id, int(item_number), field,
                             old_value or "", new_value or ""]
        if project_id:
            params.append(project_id)
        rows = conn.execute(
            """SELECT event_id, occurred_at FROM github_issue_events
               WHERE repo_id = ? AND item_number = ?
                 AND event_type = 'status_changed' AND field = ?
                 AND COALESCE(old_value, '') = ?
                 AND COALESCE(new_value, '') = ?
                 AND source = 'diff'"""
            + project_sql, params).fetchall()
        dropped = 0
        for event_id, ts in rows:
            delta = self._seconds_between(ts, occurred_at)
            if delta is not None and delta <= self.DIFF_DEDUPE_WINDOW_SECONDS:
                conn.execute(
                    "DELETE FROM github_issue_events WHERE repo_id = ?"
                    " AND item_number = ? AND event_id = ?",
                    (repo_id, int(item_number), event_id))
                dropped += 1
        return dropped

    def upsert_project_items(self, repo_id: int, items: list[dict],
                             prune: bool = False,
                             project_ids: list[str] | None = None,
                             record_diffs: bool = True) -> None:
        """Upsert board cards, typed fields and option-field change events.

        Each item carries ``project_id``, ``content_repo`` (owner/repo of its
        issue/PR content, when known) and ``fields`` (name, type, value, plus
        date/number/iteration details). ``prune=True`` deletes the cards of
        each touched project absent from this read (history tables are
        untouched).

        Option fields (``single_select``, ``iteration``) are diffed against
        the stored values before the card is replaced: a change becomes a
        ``status_changed`` row in ``github_issue_events`` with old/new value,
        ``project_id``, no actor (unavailable on a poll), ``source = 'diff'``
        and the poll time as ``occurred_at``. Events are attributed to the
        card's content repo when it is registered; only the project's home
        copy (lowest linked repo) emits them, and a matching event (another
        copy's diff or a late timeline read within the dedupe window) is not
        duplicated.
        """
        with self._lock:
            conn = self._get_conn()
            now = datetime.now(timezone.utc).isoformat()
            occurred = _to_local_naive(now)
            kept: dict[str, set[str]] = {}
            for item in items:
                project_id = item.get("project_id") or ""
                item_id = item["item_id"]
                if project_id:
                    kept.setdefault(project_id, set()).add(item_id)
                old_row = conn.execute(
                    """SELECT project_id, content_repo, content_number
                       FROM github_project_items
                       WHERE repo_id = ? AND item_id = ?""",
                    (repo_id, item_id)).fetchone()
                old_pid = str(old_row[0] or "") if old_row else ""
                old_content_repo = (old_row[1] or "") if old_row else ""
                old_content_number = old_row[2] if old_row else None
                content_repo = (item.get("content_repo")
                                or old_content_repo or "")
                old_opt: dict[str, tuple[str, str | None]] = {}
                if record_diffs and old_row is not None:
                    for r in conn.execute(
                            """SELECT field_name, field_type, value
                               FROM github_project_item_fields
                               WHERE repo_id = ? AND item_id = ?
                                 AND field_type IN ('single_select',
                                                    'iteration')""",
                            (repo_id, item_id)).fetchall():
                        old_opt[str(r[0])] = (str(r[1] or ""), r[2])
                new_opt: dict[str, tuple[str, str | None]] = {}
                if record_diffs:
                    for f in item.get("fields") or []:
                        name = f.get("name") or ""
                        ftype = f.get("type") or ""
                        if name and ftype in ("single_select", "iteration"):
                            val = f.get("value")
                            new_opt[str(name)] = (
                                ftype, None if val is None else str(val))
                conn.execute(
                    """INSERT OR REPLACE INTO github_project_items
                       (repo_id, item_id, project_title, content_type,
                        content_number, title, status, updated_at,
                        project_id, content_repo)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repo_id, item_id, item.get("project_title", ""),
                     item.get("content_type", ""), item.get("content_number"),
                     item.get("title", ""), item.get("status"), now,
                     project_id, content_repo))
                conn.execute(
                    "DELETE FROM github_project_item_fields"
                    " WHERE repo_id = ? AND item_id = ?",
                    (repo_id, item_id),
                )
                for f in item.get("fields") or []:
                    name = f.get("name") or ""
                    if not name:
                        continue
                    ftype = f.get("type") or ""
                    value = f.get("value")
                    if ftype == "date" and value is None:
                        value = f.get("date")
                    date_value = None
                    if ftype == "date":
                        date_value = f.get("date") or value
                    number_value = None
                    if ftype == "number" and value is not None:
                        try:
                            number_value = float(value)
                        except (TypeError, ValueError):
                            number_value = None
                    detail = {k: f.get(k) for k in
                              ("iteration_id", "start_date", "duration")
                              if f.get(k) is not None}
                    conn.execute(
                        """INSERT OR REPLACE INTO github_project_item_fields
                           (repo_id, item_id, project_id, field_name, field_type,
                            value, date_value, number_value, detail_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (repo_id, item_id, project_id, name, ftype,
                         None if value is None else str(value), date_value,
                         number_value,
                         json.dumps(detail, sort_keys=True) if detail else None),
                    )
                if not record_diffs or old_row is None or not old_pid:
                    # Diffs off ([github] status_history = false), first read
                    # of this card, or a legacy pre-coordination row (no
                    # project_id/field baseline): nothing to diff.
                    continue
                event_pid = str(project_id or old_pid or "")
                if not event_pid:
                    continue
                home = conn.execute(
                    "SELECT MIN(repo_id) FROM github_projects"
                    " WHERE project_id = ?", (event_pid,)).fetchone()[0]
                if home is not None and int(home) != repo_id:
                    continue  # another linked repo copy is the home
                content_number = (item.get("content_number")
                                  if item.get("content_number") is not None
                                  else old_content_number)
                if content_number is None:
                    continue
                event_repo_id = repo_id
                if content_repo:
                    rr = conn.execute(
                        """SELECT id FROM repos
                           WHERE lower(owner || '/' || repo_name) = lower(?)
                           ORDER BY id LIMIT 1""",
                        (content_repo,)).fetchone()
                    if rr is None:
                        continue  # content repo not registered: not exported
                    event_repo_id = int(rr[0])
                for name in sorted(set(old_opt) | set(new_opt)):
                    old_entry = old_opt.get(name)
                    new_entry = new_opt.get(name)
                    if old_entry is None and new_entry is None:
                        continue
                    old_val = old_entry[1] if old_entry else None
                    new_val = new_entry[1] if new_entry else None
                    if old_val == new_val:
                        continue
                    if self._has_recent_status_event(
                            conn, repo_id=event_repo_id,
                            item_number=int(content_number), field=name,
                            old_value=old_val, new_value=new_val,
                            project_id=event_pid, occurred_at=occurred):
                        continue
                    seed = "|".join(("diff", event_pid, str(item_id), name,
                                     old_val or "", new_val or "", occurred))
                    event_id = "diff:" + hashlib.sha1(
                        seed.encode("utf-8")).hexdigest()
                    conn.execute(
                        """INSERT OR IGNORE INTO github_issue_events
                           (repo_id, item_number, event_id, event_type, field,
                            old_value, new_value, actor, occurred_at,
                            fetched_at, project_id, source)
                           VALUES (?, ?, ?, 'status_changed', ?, ?, ?, NULL,
                                   ?, ?, ?, 'diff')""",
                        (event_repo_id, int(content_number), event_id, name,
                         old_val, new_val, occurred, now, event_pid))
            if prune:
                touched = set(kept) | {str(p).strip() for p in (project_ids or [])
                                       if str(p).strip()}
                for project_id in sorted(touched):
                    item_ids = kept.get(project_id, set())
                    if item_ids:
                        placeholders = ",".join("?" for _ in item_ids)
                        conn.execute(
                            "DELETE FROM github_project_items"
                            f" WHERE repo_id = ? AND project_id = ?"
                            f" AND item_id NOT IN ({placeholders})",
                            [repo_id, project_id, *sorted(item_ids)],
                        )
                    else:
                        conn.execute(
                            "DELETE FROM github_project_items"
                            " WHERE repo_id = ? AND project_id = ?",
                            (repo_id, project_id),
                        )
            conn.commit()

    def prune_unassigned_project_items(self, repo_id: int) -> int:
        """Drop legacy board cards whose ``project_id`` is NULL.

        Called only after a complete, successful read of every project of the
        repo: any still-valid card was just upserted with its ``project_id``,
        so the remaining NULL rows are old cards that no longer exist.
        """
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM github_project_items"
                " WHERE repo_id = ? AND project_id IS NULL", (repo_id,))
            conn.commit()
            return max(cur.rowcount, 0)

    def upsert_projects(self, repo_id: int, projects: list[dict]) -> None:
        """Store the Projects v2 linked to a repo (id, owner, number, title).

        Preserves the read-failure state (migration 13) of existing rows.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            for project in projects:
                pid = project.get("id") or project.get("project_id")
                if not pid:
                    continue
                conn.execute(
                    """INSERT INTO github_projects
                       (repo_id, project_id, owner, number, title, synced_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(repo_id, project_id) DO UPDATE SET
                         owner = excluded.owner,
                         number = excluded.number,
                         title = excluded.title,
                         synced_at = excluded.synced_at""",
                    (repo_id, str(pid), project.get("owner", "") or "",
                     project.get("number"), project.get("title", "") or "", now),
                )
            conn.commit()

    def record_project_read_failure(self, repo_id: int, project_id: str,
                                    error: str = "") -> None:
        """Count a failed Projects v2 card read (previous cards are kept).

        A project can be stored under several linked repos; the failure is
        recorded on every row of that project so whichever repo exports the
        board reflects it.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """UPDATE github_projects
                   SET read_failures = read_failures + 1,
                       last_read_error = ?,
                       last_failure_at = ?
                   WHERE project_id = ?""",
                (str(error or "")[:300], now, str(project_id)),
            )
            conn.commit()

    def record_project_read_success(self, repo_id: int,
                                    project_id: str,
                                    updated_at: str | None = None) -> None:
        """Clear a project's failure count after a complete card read.

        ``updated_at`` is the board's ``ProjectV2.updatedAt`` seen in the
        batched check that led to this read; when given it becomes the
        baseline the next checks compare against.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """UPDATE github_projects
                   SET read_failures = 0, last_read_error = '',
                       last_read_ok_at = ?,
                       project_updated_at = COALESCE(?, project_updated_at)
                   WHERE project_id = ?""",
                (now, updated_at or None, str(project_id)),
            )
            conn.commit()

    def get_project_read_state(self, repo_id: int,
                               project_id: str) -> dict | None:
        """Board read-failure state of one project row (None if unknown)."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT read_failures, last_read_error, last_failure_at,
                          last_read_ok_at
                   FROM github_projects
                   WHERE repo_id = ? AND project_id = ?""",
                (repo_id, str(project_id))).fetchone()
        if row is None:
            return None
        return {"failures": int(row[0] or 0), "last_error": row[1] or "",
                "last_failed_at": row[2], "last_read_ok_at": row[3]}

    def get_project_links(self, project_id: str) -> list[dict]:
        """Every repo row of a project with its read-failure and sync state."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT repo_id, read_failures, last_read_ok_at,
                          project_updated_at
                   FROM github_projects
                   WHERE project_id = ? ORDER BY repo_id""",
                (str(project_id),)).fetchall()
        return [{"repo_id": int(r[0]), "failures": int(r[1] or 0),
                 "last_read_ok_at": r[2],
                 "project_updated_at": r[3] or ""} for r in rows]

    def has_project_items(self, repo_id: int, project_id: str) -> bool:
        """True when ``repo_id`` already stores cards of this project."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT 1 FROM github_project_items
                   WHERE repo_id = ? AND project_id = ? LIMIT 1""",
                (int(repo_id), str(project_id))).fetchone()
        return row is not None

    def copy_project_items(self, src_repo_id: int, dst_repo_id: int,
                           project_id: str) -> int:
        """Copy one project's stored cards (and fields) between repo copies.

        Used when a board read is skipped by its unchanged ``updatedAt`` and a
        newly linked repo copy is still missing; the home copy keeps emitting
        the diff events. No existing card of ``dst_repo_id`` for this project
        is kept beyond the copied snapshot (it is replaced).
        """
        if int(src_repo_id) == int(dst_repo_id):
            return 0
        pid = str(project_id)
        with self._lock:
            conn = self._get_conn()
            items = conn.execute(
                """SELECT item_id, project_title, content_type,
                          content_number, title, status, updated_at,
                          project_id, content_repo
                   FROM github_project_items
                   WHERE repo_id = ? AND project_id = ?""",
                (int(src_repo_id), pid)).fetchall()
            if not items:
                return 0
            fields = conn.execute(
                """SELECT item_id, project_id, field_name, field_type, value,
                          date_value, number_value, detail_json
                   FROM github_project_item_fields
                   WHERE repo_id = ? AND item_id IN (
                     SELECT item_id FROM github_project_items
                     WHERE repo_id = ? AND project_id = ?)""",
                (int(src_repo_id), int(src_repo_id), pid)).fetchall()
            conn.execute(
                "DELETE FROM github_project_items"
                " WHERE repo_id = ? AND project_id = ?",
                (int(dst_repo_id), pid))
            for row in items:
                conn.execute(
                    """INSERT OR REPLACE INTO github_project_items
                       (repo_id, item_id, project_title, content_type,
                        content_number, title, status, updated_at,
                        project_id, content_repo)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (int(dst_repo_id), *row))
            for row in fields:
                conn.execute(
                    """INSERT OR REPLACE INTO github_project_item_fields
                       (repo_id, item_id, project_id, field_name, field_type,
                        value, date_value, number_value, detail_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (int(dst_repo_id), *row))
            conn.commit()
            return len(items)

    def list_failed_projects(self, repo_id: int | None = None) -> list[dict]:
        """Projects whose last card read failed (consecutive failures > 0)."""
        sql = """SELECT repo_id, project_id, title, read_failures,
                        last_read_error, last_failure_at, last_read_ok_at
                 FROM github_projects WHERE read_failures > 0"""
        params: list[Any] = []
        if repo_id is not None:
            sql += " AND repo_id = ?"
            params.append(int(repo_id))
        sql += " ORDER BY repo_id, project_id"
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [
            {"repo_id": r[0], "project_id": r[1], "title": r[2] or "",
             "failures": int(r[3] or 0), "last_error": r[4] or "",
             "last_failed_at": r[5], "last_read_ok_at": r[6]}
            for r in rows
        ]

    def find_project_by_owner_number(self, owner: str,
                                     number: int) -> dict | None:
        """Find a stored Project v2 by owner (org or user) and number."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT repo_id, project_id, owner, number, title
                   FROM github_projects
                   WHERE lower(owner) = lower(?) AND number = ?
                   ORDER BY repo_id LIMIT 1""",
                (owner, int(number)),
            ).fetchone()
        if row is None:
            return None
        return {"repo_id": row[0], "project_id": row[1], "owner": row[2],
                "number": row[3], "title": row[4]}

    def list_projects(self, repo_id: int) -> list[dict]:
        """Projects v2 stored for one repo."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT project_id, owner, number, title
                   FROM github_projects WHERE repo_id = ? ORDER BY number,
                   project_id""",
                (repo_id,),
            ).fetchall()
        return [
            {"project_id": r[0], "owner": r[1], "number": r[2], "title": r[3]}
            for r in rows
        ]

    def list_project_items(self, repo_id: int) -> list[dict]:
        """Board cards with every stored field value (contract read)."""
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT item_id, project_title, content_type, content_number,
                          title, status, project_id, content_repo
                   FROM github_project_items
                   WHERE repo_id = ? ORDER BY item_id""",
                (repo_id,),
            ).fetchall()
            frows = conn.execute(
                """SELECT item_id, field_name, field_type, value, date_value,
                          number_value, detail_json
                   FROM github_project_item_fields
                   WHERE repo_id = ? ORDER BY item_id, field_name""",
                (repo_id,),
            ).fetchall()
        fields: dict[str, list[dict]] = {}
        for item_id, name, ftype, value, date_value, number_value, detail_json in frows:
            fields.setdefault(item_id, []).append({
                "name": name, "type": ftype, "value": value,
                "date": date_value, "number": number_value,
                "detail": json.loads(detail_json) if detail_json else {},
            })
        return [
            {
                "item_id": r[0], "project_title": r[1], "content_type": r[2],
                "content_number": r[3], "title": r[4], "status": r[5],
                "project_id": r[6] or "", "content_repo": r[7] or "",
                "fields": fields.get(r[0], []),
            }
            for r in rows
        ]

    # --- References (E19 change 2) ---

    def replace_references(self, repo_id: int, source_number: int,
                           source_field: str, source_id: str,
                           refs: list[dict]) -> int:
        """Replace one source's references; idempotent on the same input.

        ``source_field`` is ``title``, ``body``, ``comment`` or ``api``;
        ``source_id`` is the comment id for comments (empty otherwise).
        """
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                "DELETE FROM github_references WHERE repo_id = ?"
                " AND source_number = ? AND source_field = ? AND source_id = ?",
                (repo_id, int(source_number), source_field, source_id or ""),
            )
            inserted = 0
            for ref in refs:
                cur = conn.execute(
                    """INSERT OR IGNORE INTO github_references
                       (repo_id, source_number, source_field, source_id, ref_type,
                        target_repo, target_number, target_code)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repo_id, int(source_number), source_field, source_id or "",
                     ref.get("ref_type", ""), ref.get("target_repo", "") or "",
                     int(ref.get("target_number") or 0),
                     ref.get("target_code", "") or ""),
                )
                inserted += max(cur.rowcount, 0)
            conn.commit()
            return inserted

    def get_references(self, repo_id: int,
                       source_number: int | None = None) -> list[dict]:
        """Stored references of a repo (or of one source element)."""
        sql = """SELECT source_number, source_field, source_id, ref_type,
                        target_repo, target_number, target_code
                 FROM github_references WHERE repo_id = ?"""
        params: list[Any] = [repo_id]
        if source_number is not None:
            sql += " AND source_number = ?"
            params.append(int(source_number))
        sql += " ORDER BY source_number, source_field, source_id, ref_type,"\
               " target_repo, target_number, target_code"
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [
            {"source_number": r[0], "source_field": r[1], "source_id": r[2],
             "ref_type": r[3], "target_repo": r[4],
             "target_number": r[5], "target_code": r[6]}
            for r in rows
        ]

    # --- Issue timeline events (E19 change 3) ---

    def upsert_issue_events(self, repo_id: int, item_number: int,
                            events: list[dict]) -> int:
        """Store timeline/GraphQL events idempotently (``INSERT OR IGNORE``).

        ``project_id`` and ``source`` are stored with the event (``source``
        defaults to ``timeline``). A ``status_changed`` event from a timeline
        or GraphQL read replaces a matching ``diff`` event of the same
        transition within ``DIFF_DEDUPE_WINDOW_SECONDS``; a ``diff`` event
        with a matching stored event is skipped. Returns how many rows were
        new; reading the same history again adds nothing.
        """
        now = datetime.now(timezone.utc).isoformat()
        inserted = 0
        with self._lock:
            conn = self._get_conn()
            for ev in events:
                source = str(ev.get("source") or "timeline")
                project_id = str(ev.get("project_id") or "")
                occurred_at = _to_local_naive(ev.get("occurred_at") or "")
                if ev.get("event_type") == "status_changed":
                    if source == "diff" and self._has_recent_status_event(
                            conn, repo_id=repo_id,
                            item_number=int(item_number),
                            field=ev.get("field") or "",
                            old_value=ev.get("old_value"),
                            new_value=ev.get("new_value"),
                            project_id=project_id,
                            occurred_at=occurred_at):
                        continue
                    if source != "diff":
                        self._drop_matching_diff_events(
                            conn, repo_id=repo_id,
                            item_number=int(item_number),
                            field=ev.get("field") or "",
                            old_value=ev.get("old_value"),
                            new_value=ev.get("new_value"),
                            project_id=project_id,
                            occurred_at=occurred_at)
                cur = conn.execute(
                    """INSERT OR IGNORE INTO github_issue_events
                       (repo_id, item_number, event_id, event_type, field,
                        old_value, new_value, actor, occurred_at, fetched_at,
                        project_id, source)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (repo_id, int(item_number), str(ev["event_id"]),
                     ev["event_type"], ev.get("field") or "",
                     ev.get("old_value"), ev.get("new_value"),
                     ev.get("actor"), occurred_at, now, project_id, source),
                )
                inserted += max(cur.rowcount, 0)
            conn.commit()
        return inserted

    def mark_issue_events_synced(self, repo_id: int, item_number: int,
                                 event_count: int = 0,
                                 status_synced: bool = True) -> None:
        """Record that this element's timeline was read (even with 0 events).

        ``status_synced`` records the GraphQL Project status-history read
        (migration 12): ``True`` sets ``status_fetched_at``; ``False`` leaves
        it pending for the next read without clearing a previous marker.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """INSERT INTO github_issue_event_sync
                   (repo_id, item_number, event_count, fetched_at, status,
                    gone_reason, gone_at, status_fetched_at)
                   VALUES (?, ?, ?, ?, 'synced', NULL, NULL, ?)
                   ON CONFLICT(repo_id, item_number) DO UPDATE SET
                     event_count = excluded.event_count,
                     fetched_at = excluded.fetched_at,
                     status = 'synced',
                     gone_reason = NULL,
                     gone_at = NULL,
                     status_fetched_at = COALESCE(
                       excluded.status_fetched_at,
                       github_issue_event_sync.status_fetched_at)""",
                (repo_id, int(item_number), int(event_count), now,
                 now if status_synced else None),
            )
            conn.commit()

    def mark_issue_events_gone(self, repo_id: int, item_number: int,
                               reason: str = "not_found") -> bool:
        """Mark an element as ``gone`` with its reason and date (migration 11).

        ``not_found`` means the repo was readable and GitHub answered 404/410
        for this element; ``access`` (or a legacy row without a reason) is
        retried once the repo answers again. Returns True only when the
        element changes to that gone state, so callers log the transition once.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT status, gone_reason FROM github_issue_event_sync"
                " WHERE repo_id = ? AND item_number = ?",
                (repo_id, int(item_number))).fetchone()
            if row is not None and row[0] == "gone" and row[1] == reason:
                return False
            conn.execute(
                """INSERT INTO github_issue_event_sync
                   (repo_id, item_number, event_count, fetched_at, status,
                    gone_reason, gone_at)
                   VALUES (?, ?, 0, ?, 'gone', ?, ?)
                   ON CONFLICT(repo_id, item_number) DO UPDATE SET
                     event_count = 0,
                     fetched_at = excluded.fetched_at,
                     status = 'gone',
                     gone_reason = excluded.gone_reason,
                     gone_at = excluded.gone_at""",
                (repo_id, int(item_number), now, reason, now),
            )
            conn.commit()
            return True

    def get_issue_event_sync(self, repo_id: int,
                             item_number: int) -> dict | None:
        """Timeline sync marker of one element (status, reason and date)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT status, event_count, fetched_at, gone_reason, gone_at,"
                " status_fetched_at"
                " FROM github_issue_event_sync"
                " WHERE repo_id = ? AND item_number = ?",
                (repo_id, int(item_number))).fetchone()
        if row is None:
            return None
        return {"status": row[0], "event_count": row[1], "fetched_at": row[2],
                "gone_reason": row[3], "gone_at": row[4],
                "status_fetched_at": row[5]}

    def get_issue_event_sync_status(self, repo_id: int,
                                    item_number: int) -> str | None:
        """``synced``, ``gone`` or None when the element has no marker."""
        row = self.get_issue_event_sync(repo_id, item_number)
        return row["status"] if row else None

    def list_issue_events_gone(self, repo_id: int,
                               retryable_only: bool = False) -> list[int]:
        """Element numbers marked ``gone``; optionally only retryable ones.

        Retryable are elements whose reason is ``access`` or absent (marked
        before migration 11, when a repo-level 404/403 was mistaken for
        deleted elements). ``not_found`` elements stay gone.
        """
        sql = ("SELECT item_number FROM github_issue_event_sync"
               " WHERE repo_id = ? AND status = 'gone'")
        if retryable_only:
            sql += " AND (gone_reason IS NULL OR gone_reason = 'access')"
        sql += " ORDER BY item_number"
        with self._lock:
            rows = self._get_conn().execute(sql, (repo_id,)).fetchall()
        return [int(r[0]) for r in rows]

    def reset_issue_events_gone(self, repo_id: int) -> int:
        """Make retryable ``gone`` elements pending again (repo answered).

        Deletes only the sync markers of retryable gone rows so
        ``list_issues_missing_events`` returns them; ``not_found`` rows stay.
        """
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM github_issue_event_sync"
                " WHERE repo_id = ? AND status = 'gone'"
                " AND (gone_reason IS NULL OR gone_reason = 'access')",
                (repo_id,))
            conn.commit()
            return max(cur.rowcount, 0)

    def get_issue_events(self, repo_id: int,
                         item_number: int | None = None) -> list[dict]:
        """Timeline events of a repo (or one element), oldest first."""
        sql = """SELECT item_number, event_id, event_type, field, old_value,
                        new_value, actor, occurred_at, project_id, source
                 FROM github_issue_events WHERE repo_id = ?"""
        params: list[Any] = [repo_id]
        if item_number is not None:
            sql += " AND item_number = ?"
            params.append(int(item_number))
        sql += " ORDER BY item_number, occurred_at, event_id"
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [
            {"item_number": r[0], "event_id": r[1], "event_type": r[2],
             "field": r[3], "old_value": r[4], "new_value": r[5],
             "actor": r[6], "occurred_at": r[7], "project_id": r[8] or "",
             "source": r[9] or "timeline"}
            for r in rows
        ]

    def list_issues_missing_events(self, repo_id: int,
                                   limit: int | None = None) -> list[int]:
        """Cached elements whose timeline/status history is pending.

        Elements with Projects movement captured as a poll diff come first
        (newest movement first), then the rest newest first: the report window
        needs the exact history of a card that moved even when the issue's
        ``updated_at`` did not change.
        """
        sql = """SELECT i.number FROM github_issues i
                 LEFT JOIN github_issue_event_sync s
                   ON s.repo_id = i.repo_id AND s.item_number = i.number
                 WHERE i.repo_id = ?
                   AND (s.item_number IS NULL
                        OR (s.status = 'synced'
                            AND s.status_fetched_at IS NULL))
                 ORDER BY CASE WHEN EXISTS (
                            SELECT 1 FROM github_issue_events e
                            WHERE e.repo_id = i.repo_id
                              AND e.item_number = i.number
                              AND e.source = 'diff') THEN 0 ELSE 1 END,
                          i.updated_at DESC, i.number DESC"""
        params: list[Any] = [repo_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [r[0] for r in rows]

    def list_project_moved_missing_events(
            self, repo_id: int, limit: int | None = None) -> list[int]:
        """Elements whose exact history is pending after a Projects movement.

        A poll-diff event newer than the element's last successful GraphQL
        status read (or an element never status-read) needs its exact history
        read, even when the issue's ``updated_at`` did not change. Once
        ``mark_issue_events_synced`` records a newer ``status_fetched_at`` the
        element leaves this list (a non-Status option-field diff that GraphQL
        cannot replace stays in the history but is not retried forever).
        """
        sql = """SELECT i.number FROM github_issues i
                 LEFT JOIN github_issue_event_sync s
                   ON s.repo_id = i.repo_id AND s.item_number = i.number
                 WHERE i.repo_id = ?
                   AND (s.item_number IS NULL OR s.status != 'gone')
                   AND EXISTS (
                     SELECT 1 FROM github_issue_events e
                     WHERE e.repo_id = i.repo_id
                       AND e.item_number = i.number
                       AND e.source = 'diff'
                       AND (s.item_number IS NULL
                            OR s.status_fetched_at IS NULL
                            OR e.fetched_at > s.status_fetched_at))
                 ORDER BY (SELECT MAX(e.fetched_at)
                           FROM github_issue_events e
                           WHERE e.repo_id = i.repo_id
                             AND e.item_number = i.number
                             AND e.source = 'diff') DESC,
                          i.number DESC"""
        params: list[Any] = [repo_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [r[0] for r in rows]

    def list_all_issue_numbers(self, repo_id: int,
                               limit: int | None = None) -> list[int]:
        """Every cached element, least recently read first (``--all``).

        Elements with no sync marker come first, then the oldest
        ``fetched_at``; rerunning rotates over the whole cache.
        """
        sql = """SELECT i.number FROM github_issues i
                 LEFT JOIN github_issue_event_sync s
                   ON s.repo_id = i.repo_id AND s.item_number = i.number
                 WHERE i.repo_id = ?
                   AND (s.item_number IS NULL OR s.status != 'gone')
                 ORDER BY CASE WHEN s.fetched_at IS NULL THEN 0 ELSE 1 END,
                          s.fetched_at ASC, i.number DESC"""
        params: list[Any] = [repo_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [r[0] for r in rows]

    # --- Issue hierarchy sync marker (E19 W3) ---

    def mark_issue_hierarchy_synced(self, repo_id: int, item_number: int,
                                    synced_updated_at: str,
                                    reason: str = "") -> None:
        """Record the issue ``updated_at`` whose hierarchy was processed.

        ``reason`` is empty when GitHub returned the issue and e.g.
        ``not_found`` when it did not (deleted or converted to a PR), so the
        issue leaves the pending list instead of consuming the poll cap.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """INSERT OR REPLACE INTO github_issue_hierarchy_sync
                   (repo_id, item_number, synced_updated_at, fetched_at, reason)
                   VALUES (?, ?, ?, ?, ?)""",
                (repo_id, int(item_number), synced_updated_at or "", now,
                 reason or ""),
            )
            conn.commit()

    def get_issue_hierarchy_sync(self, repo_id: int,
                                 item_number: int) -> dict | None:
        """Hierarchy marker of one issue (synced ``updated_at`` and reason)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT synced_updated_at, fetched_at, reason"
                " FROM github_issue_hierarchy_sync"
                " WHERE repo_id = ? AND item_number = ?",
                (repo_id, int(item_number))).fetchone()
        if row is None:
            return None
        return {"synced_updated_at": row[0], "fetched_at": row[1],
                "reason": row[2]}

    def list_issues_missing_hierarchy(
        self, repo_id: int, limit: int | None = None,
    ) -> list[tuple[int, str]]:
        """Cached issues whose hierarchy marker is absent or stale.

        Returns ``(number, updated_at)`` newest first; PRs are excluded.
        """
        sql = """SELECT i.number, i.updated_at FROM github_issues i
                 LEFT JOIN github_issue_hierarchy_sync h
                   ON h.repo_id = i.repo_id AND h.item_number = i.number
                 WHERE i.repo_id = ?
                   AND COALESCE(i.is_pull_request, 0) = 0
                   AND (h.item_number IS NULL
                        OR h.synced_updated_at != i.updated_at)
                 ORDER BY i.updated_at DESC, i.number DESC"""
        params: list[Any] = [repo_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [(int(r[0]), r[1]) for r in rows]

    def get_issue_updated_map(self, repo_id: int) -> dict[int, str]:
        """``{number: updated_at}`` of every cached issue and PR."""
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT number, updated_at FROM github_issues WHERE repo_id = ?",
                (repo_id,),
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def get_issues(self, repo_id: int, state: str | None = None,
                   *, issues_only: bool = False) -> list[dict]:
        """SELECT con filtro opcional de state. Parsear assignees/labels de JSON."""
        with self._lock:
            where = "repo_id = ?"
            params: list[Any] = [repo_id]
            if state:
                where += " AND state = ?"
                params.append(state)
            if issues_only:
                where += " AND COALESCE(is_pull_request, 0) = 0"
            
            rows = self._get_conn().execute(
                f"""SELECT number, title, state, author, assignees, labels,
                           milestone_number, created_at, updated_at, closed_at, body,
                           is_pull_request, pr_state, pr_merged_at
                    FROM github_issues WHERE {where} ORDER BY updated_at DESC""",
                params
            ).fetchall()
        
        return [
            {
                "number": r[0], "title": r[1], "state": r[2], "author": r[3],
                "assignees": json.loads(r[4]) if r[4] else [], "labels": json.loads(r[5]) if r[5] else [], "milestone_number": r[6],
                "created_at": r[7], "updated_at": r[8], "closed_at": r[9],
                "body": r[10], "is_pull_request": r[11], "pr_state": r[12],
                "pr_merged_at": r[13],
            }
            for r in rows
        ]

    def get_pr_pipeline(self, repo_id: int) -> dict[str, list]:
        """Agrupa PRs por pr_state para la vista kanban.
        Returns: {"draft": [...], "review": [...], "approved": [...], "merged": [...], "closed": [...]}
        """
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT number, title, author, pr_state, pr_merged_at, updated_at, assignees, labels
                   FROM github_issues
                   WHERE repo_id = ? AND is_pull_request = 1
                   ORDER BY updated_at DESC""",
                (repo_id,)
            ).fetchall()
        
        stats = self.get_pr_stats(repo_id)
        pipeline = {"draft": [], "review": [], "approved": [], "merged": [], "closed": []}
        for r in rows:
            pr = {
                "number": r[0], "title": r[1], "author": r[2],
                "pr_state": r[3] or "review", "merged_at": r[4],
                "updated_at": r[5], "assignees": json.loads(r[6]) if r[6] else [], "labels": json.loads(r[7]) if r[7] else [],
            }
            # Per-PR stats (#80): None until fetched (no token, not yet synced).
            st = stats.get(r[0])
            pr["additions"] = st["additions"] if st else None
            pr["deletions"] = st["deletions"] if st else None
            pr["changed_files"] = st["changed_files"] if st else None
            pr["closes"] = st["closes"] if st else []
            state = pr["pr_state"]
            if state in pipeline:
                pipeline[state].append(pr)
        return pipeline

    def get_pr_updated_map(self, repo_id: int) -> dict[int, str]:
        """``{pr_number: updated_at}`` of the cached PRs (local naive)."""
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT number, updated_at FROM github_issues"
                " WHERE repo_id = ? AND is_pull_request = 1",
                (repo_id,),
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def get_pr_stats_updated_map(self, repo_id: int) -> dict[int, str | None]:
        """``{pr_number: pr_updated_at}`` of the PRs that already have stats."""
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT pr_number, pr_updated_at FROM github_pr_stats"
                " WHERE repo_id = ?",
                (repo_id,),
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def upsert_pr_stats(self, repo_id: int, stats: list[dict]) -> None:
        """Store per-PR stats and replace each PR's closing references (#80).

        ``stats`` items: ``number, additions, deletions, changed_files,
        updated_at, closing_refs`` (list of ``(issue_repo, issue_number)``),
        ``closing_refs_total``. One transaction; rerunning with the same input
        leaves the same rows.
        """
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            conn = self._get_conn()
            try:
                for st in stats:
                    conn.execute(
                        """INSERT OR REPLACE INTO github_pr_stats
                           (repo_id, pr_number, additions, deletions,
                            changed_files, pr_updated_at, closing_refs_total,
                            fetched_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (repo_id, st["number"], st["additions"], st["deletions"],
                         st["changed_files"], st.get("updated_at"),
                         st.get("closing_refs_total", 0), now),
                    )
                    conn.execute(
                        "DELETE FROM github_pr_closing_refs"
                        " WHERE repo_id = ? AND pr_number = ?",
                        (repo_id, st["number"]),
                    )
                    conn.executemany(
                        """INSERT OR IGNORE INTO github_pr_closing_refs
                           (repo_id, pr_number, issue_repo, issue_number)
                           VALUES (?, ?, ?, ?)""",
                        [(repo_id, st["number"], r, n)
                         for r, n in st.get("closing_refs", [])],
                    )
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                raise

    def list_prs_missing_stats(self, repo_id: int, limit: int | None = None) -> list[int]:
        """Cached PR numbers without stats, newest first (backfill, #80)."""
        sql = """SELECT i.number FROM github_issues i
                 LEFT JOIN github_pr_stats s
                   ON s.repo_id = i.repo_id AND s.pr_number = i.number
                 WHERE i.repo_id = ? AND i.is_pull_request = 1
                   AND s.pr_number IS NULL
                 ORDER BY i.number DESC"""
        params: list[Any] = [repo_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [r[0] for r in rows]

    def get_pr_stats(self, repo_id: int) -> dict[int, dict]:
        """``{pr_number: {additions, deletions, changed_files, closes}}``.

        ``closes`` is a sorted list of qualified ``owner/repo#n`` strings.
        """
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT pr_number, additions, deletions, changed_files
                   FROM github_pr_stats WHERE repo_id = ?""",
                (repo_id,),
            ).fetchall()
            refs = conn.execute(
                """SELECT pr_number, issue_repo, issue_number
                   FROM github_pr_closing_refs WHERE repo_id = ?
                   ORDER BY issue_repo, issue_number""",
                (repo_id,),
            ).fetchall()
        out = {
            r[0]: {"additions": r[1], "deletions": r[2],
                   "changed_files": r[3], "closes": []}
            for r in rows
        }
        for pr, issue_repo, n in refs:
            if pr in out:
                out[pr]["closes"].append(f"{issue_repo}#{n}")
        return out

    def get_milestones(self, repo_id: int) -> list[dict]:
        """SELECT * con estado, open/closed counts, due_on."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT number, title, state, due_on, open_issues, closed_issues, updated_at
                   FROM github_milestones
                   WHERE repo_id = ?
                   ORDER BY due_on ASC NULLS LAST""",
                (repo_id,)
            ).fetchall()
        
        return [
            {
                "number": r[0], "title": r[1], "state": r[2], "due_on": r[3],
                "open_issues": r[4], "closed_issues": r[5], "updated_at": r[6],
            }
            for r in rows
        ]

    def get_project_board(self, repo_id: int) -> dict[str, list]:
        """Agrupa project items por status (columna del board).
        Returns: {"Todo": [...], "In Progress": [...], "Done": [...], ...}
        """
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT item_id, project_title, content_type, content_number, title, status
                   FROM github_project_items
                   WHERE repo_id = ?
                   ORDER BY updated_at DESC""",
                (repo_id,)
            ).fetchall()
        
        board: dict[str, list] = {}
        for r in rows:
            item = {
                "item_id": r[0], "project_title": r[1], "content_type": r[2],
                "content_number": r[3], "title": r[4], "status": r[5],
            }
            status = r[5] or "Todo"
            if status not in board:
                board[status] = []
            board[status].append(item)
        return board

    # --- Digests ---

    def get_digest(self, repo_id: int, date: str, period: str, level: int) -> dict | None:
        """Lee digest cacheado de SQLite."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT content_json FROM daily_digests
                   WHERE repo_id = ? AND date = ? AND period = ? AND digest_level = ?""",
                (repo_id, date, period, level)
            ).fetchone()

        if row and row[0]:
            import json
            try:
                return json.loads(row[0])
            except json.JSONDecodeError:
                pass
        return None

    def store_digest(self, repo_id: int, date: str, period: str,
                     level: int, content: dict) -> None:
        """Guarda digest en cache."""
        import json
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        content_json = json.dumps(content, ensure_ascii=False)

        with self._lock:
            self._get_conn().execute(
                """INSERT OR REPLACE INTO daily_digests
                   (repo_id, date, period, digest_level, content_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (repo_id, date, period, level, content_json, now)
            )
            self._get_conn().commit()

    def delete_cached(self, repo_id: int, date: str, period: str) -> None:
        """Borra todas las filas de cache para (repo_id, date, period) — todos los niveles."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM daily_digests WHERE repo_id=? AND date=? AND period=?",
                (repo_id, date, period),
            )
            self._conn.commit()

    def list_cached_digests(self, repo_id: int, period: str = "daily",
                            limit: int = 30) -> list[dict]:
        """Lista fechas con digests cacheados, retorna nivel máximo por fecha."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT date, MAX(digest_level) AS digest_level, MAX(created_at) AS created_at
                   FROM daily_digests
                   WHERE repo_id = ? AND period = ?
                   GROUP BY date
                   ORDER BY date DESC LIMIT ?""",
                (repo_id, period, limit)
            ).fetchall()

        return [{"date": r[0], "level": r[1], "created_at": r[2]} for r in rows]

    def get_commit_days(self, repo_id: int, limit: int = 30) -> list[str]:
        """Lista de fechas distintas con commits. ORDER BY date DESC."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT DISTINCT DATE(timestamp) as day
                   FROM git_commits
                   WHERE repo_id = ?
                   ORDER BY day DESC LIMIT ?""",
                (repo_id, limit)
            ).fetchall()
        return [r[0] for r in rows]
