"""Export already-saved digests to Markdown and JSON (``moolmesh.digest.v1``).

Reads only ``daily_digests`` (plus ``repos``) from ``github.db`` in read-only
mode. Never calls an LLM and never generates a digest. Each exported digest is
written as ``DIR/<repo-slug>/<period>-<date>.md`` and ``.json`` atomically
(temp ``.tmp`` in the same directory, ``fsync``, ``os.replace``), is idempotent
by content hash (an unchanged export does not rewrite or touch mtimes) and
creates new directories with mode 0700 and files with mode 0600.

Contract: ``docs/DIGEST-EXPORT.md`` and
``docs/schema/digest.v1.schema.json``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from hub import localtime
from hub.config import masked_label
from hub.digests.backfill import (
    BackfillError, _repo_label, enumerate_dates, resolve_since, select_repos,
)
from hub.digests.privacy import mask_repo_text

SCHEMA = "moolmesh.digest.v1"
DATE_RE = re.compile(r"(\d+)([dw])", re.IGNORECASE)
_EXPORTED_LINE = re.compile(r"^exported_at:.*$", re.MULTILINE)


class ExportError(ValueError):
    """Invalid arguments or prerequisites for ``mool digest export``."""


def _slug_segment(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or ""))
    return re.sub(r"\.{2,}", "_", slug).strip(".-")


def repo_slug(label: str, hide: bool = False) -> str:
    """Filesystem-safe, collision-resistant directory name for a repo label.

    The ``/`` separating owner and repo becomes ``__`` and each segment is
    sanitized separately, so labels that only differ in where the slash falls
    do not collide (``a-b/c`` -> ``a-b__c``, ``a/b-c`` -> ``a__b-c``).
    With ``hide`` the label is first masked with ``masked_label``; the slug is
    derived from that masked label, never from the real owner/repo.
    """
    raw = masked_label(label, True) if hide else label
    parts = [_slug_segment(part) for part in str(raw or "").split("/")]
    return "__".join(part for part in parts if part) or "repo"


def resolve_until(value: str, today_day: str | None = None) -> str:
    """Resolve ``--until`` (``Nd``, ``Nw`` or ``YYYY-MM-DD``) to a local day."""
    if not isinstance(value, str) or not value.strip():
        raise ExportError("--until inválido (Nd, Nw o YYYY-MM-DD)")
    if today_day is None:
        today_day = localtime.today()
    raw = value.strip()
    match = DATE_RE.fullmatch(raw)
    if match:
        amount = int(match.group(1))
        if amount <= 0:
            raise ExportError(
                f"--until inválido: {value!r} (N debe ser mayor que 0)")
        days = amount if match.group(2).lower() == "d" else 7 * amount
        return localtime.shift_day(today_day, -days)
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise ExportError(
            f"--until inválido: {value!r} (usá 60d, Nw o YYYY-MM-DD)"
        ) from exc


def resolve_range(since: str, until: str | None = None,
                  today_day: str | None = None) -> tuple[str, str]:
    """Resolve the inclusive (start, end) range for the export."""
    if today_day is None:
        today_day = localtime.today()
    try:
        start, end = resolve_since(since, today_day)
    except BackfillError as exc:
        raise ExportError(str(exc)) from None
    if until is not None:
        end = resolve_until(until, today_day)
    if start > end:
        raise ExportError(f"--since {start} es posterior a --until {end}")
    return start, end


def _utc_now(now: Any = None) -> str:
    if callable(now):
        now = now()
    if isinstance(now, str) and now.strip():
        return now.strip()
    if isinstance(now, datetime):
        dt = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _narrative_for(digest: dict[str, Any]) -> str:
    narrative = digest.get("narrative")
    if isinstance(narrative, str) and narrative.strip():
        return narrative
    text = digest.get("text")
    return text if isinstance(text, str) else ""


def _count(value: Any) -> int:
    if isinstance(value, (list, tuple, set, dict)):
        return len(value)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return 0


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def build_figures(stats: dict[str, Any] | None) -> dict[str, int]:
    stats = stats if isinstance(stats, dict) else {}
    return {
        "commits": _int(stats.get("commits")),
        "lines_added": _int(stats.get("loc_added")),
        "lines_removed": _int(stats.get("loc_removed")),
        "authors": _count(stats.get("authors")),
        "prs_merged": _count(stats.get("prs_merged")),
        "prs_opened": _count(stats.get("prs_opened")),
        "issues_closed": _count(stats.get("issues_closed")),
        "issues_opened": _count(stats.get("issues_opened")),
    }


def build_document(*, repo: str, period: str, date_value: str, level: int,
                   narrative: str, figures: dict[str, int],
                   generated_at: str, exported_at: str,
                   moolmesh_version: str,
                   hide_project_names: bool = False,
                   real_repo_label: str | None = None) -> dict[str, Any]:
    """Build one ``moolmesh.digest.v1`` document."""
    real_label = real_repo_label if real_repo_label is not None else repo
    if hide_project_names:
        repo_out = masked_label(real_label, True)
        narrative = mask_repo_text(narrative, real_label)
    else:
        repo_out = repo
    doc: dict[str, Any] = {
        "schema": SCHEMA,
        "repo": repo_out,
        "period": period,
        ("date" if period == "daily" else "week_start"): date_value,
        "level": int(level),
        "narrative": narrative,
        "figures": figures,
        "generated_at": generated_at,
        "exported_at": exported_at,
        "moolmesh_version": moolmesh_version,
    }
    return doc


def dumps(doc: dict[str, Any]) -> str:
    """Canonical JSON: sorted keys, 2-space indent, UTF-8, trailing newline."""
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _yaml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def render_markdown(doc: dict[str, Any]) -> str:
    """Markdown with YAML front matter (same key fields) + the narrative."""
    date_key = "date" if doc.get("period") == "daily" else "week_start"
    lines = ["---"]
    for key in ("schema", "repo", "period"):
        lines.append(f"{key}: {_yaml_scalar(doc.get(key, ''))}")
    if date_key in doc:
        lines.append(f"{date_key}: {_yaml_scalar(doc[date_key])}")
    lines.append(f"level: {_yaml_scalar(doc.get('level', 0))}")
    figures = doc.get("figures") if isinstance(doc.get("figures"), dict) else {}
    lines.append("figures:")
    for key in sorted(figures):
        lines.append(f"  {key}: {_yaml_scalar(figures[key])}")
    for key in ("generated_at", "exported_at", "moolmesh_version"):
        lines.append(f"{key}: {_yaml_scalar(doc.get(key, ''))}")
    lines.append("---")
    body = str(doc.get("narrative") or "").strip()
    if body:
        return "\n".join(lines) + "\n\n" + body + "\n"
    return "\n".join(lines) + "\n"


def content_hash(doc: dict[str, Any]) -> str:
    """Hash of the export payload, excluding the volatile ``exported_at``."""
    payload = {k: v for k, v in doc.items() if k != "exported_at"}
    raw = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _existing_json_payload(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _existing_exported_at(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("exported_at")
    return value if isinstance(value, str) and value.strip() else None


def _md_comparable(text: str) -> str:
    return _EXPORTED_LINE.sub('exported_at: "__volatile__"', text)


def _md_exported_at(text: str | None) -> str | None:
    if not text:
        return None
    match = re.search(r"^exported_at:\s*(.+?)\s*$", text, re.MULTILINE)
    if not match:
        return None
    raw = match.group(1)
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw.strip('"')
    return value if isinstance(value, str) and value.strip() else None


def _ensure_private_dir(path: Path) -> None:
    if path.is_dir():
        return
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            continue
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass


def write_atomic_private(path: Path, text: str) -> None:
    """Atomic write via ``.tmp`` + ``fsync`` + ``os.replace``; file mode 0600."""
    _ensure_private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
            try:
                os.fchmod(fh.fileno(), 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _load_repos(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(repos)")}
    if not columns:
        raise ExportError("github.db no tiene repositorios registrados")
    select = ("id, path, remote_url, owner, repo_name, added_at,"
              " last_fetch_at, history_complete, kind, github_id")
    rows = conn.execute(f"SELECT {select} FROM repos ORDER BY id").fetchall()
    return [
        {
            "id": r[0], "path": r[1], "remote_url": r[2], "owner": r[3],
            "repo_name": r[4], "added_at": r[5], "last_fetch_at": r[6],
            "history_complete": bool(r[7]), "kind": r[8] or "code",
            "github_id": r[9],
        }
        for r in rows
    ]


def _digest_rows(conn: sqlite3.Connection, repo_id: int, value: str,
                 period: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT digest_level, content_json, created_at
           FROM daily_digests
           WHERE repo_id = ? AND date = ? AND period = ?
           ORDER BY digest_level DESC""",
        (repo_id, value, period),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for level, content_json, created_at in rows:
        try:
            content = json.loads(content_json) if content_json else {}
        except (ValueError, TypeError):
            continue
        if not isinstance(content, dict):
            continue
        out.append({"level": int(level), "content": content,
                    "created_at": created_at or ""})
    return out


def run_export(
    github_db: str | Path | None = None,
    *,
    since: str,
    until: str | None = None,
    period: str = "daily",
    repo_filter: str | None = None,
    out_dir: str | Path,
    min_level: int = 3,
    hide_project_names: bool = False,
    today_day: str | None = None,
    now: Any = None,
    emit: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Export saved digests in the range; never calls an LLM."""
    if period not in ("daily", "weekly"):
        raise ExportError(f"--period inválido: {period!r} (daily o weekly)")
    if isinstance(min_level, bool):
        raise ExportError("--min-level debe ser un entero entre 1 y 3")
    try:
        min_level = int(min_level)
    except (TypeError, ValueError) as exc:
        raise ExportError("--min-level debe ser un entero entre 1 y 3") from exc
    if min_level < 1 or min_level > 3:
        raise ExportError("--min-level debe ser un entero entre 1 y 3")
    if out_dir is None or not str(out_dir).strip():
        raise ExportError("--dir es obligatorio")
    emit_out = emit or (lambda line: print(line, flush=True))
    start, end = resolve_range(since, until, today_day)
    dates = enumerate_dates(period, start, end)
    if github_db is None:
        from hub.cache.git_store import GitStore
        github_db = GitStore.DEFAULT_DB_PATH
    if not os.path.exists(github_db):
        raise ExportError(
            "github.db no existe: registrá repos con mool repo add")
    try:
        from hub.sqlite_ro import connect_ro
        conn = connect_ro(github_db)
    except sqlite3.Error as exc:
        raise ExportError(f"no se pudo abrir github.db: {exc}") from None
    try:
        try:
            all_repos = _load_repos(conn)
        except sqlite3.Error as exc:
            raise ExportError(f"github.db no se pudo leer: {exc}") from None
        try:
            repos = select_repos(all_repos, repo_filter)
        except BackfillError as exc:
            raise ExportError(str(exc)) from None
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "daily_digests" not in tables:
            raise ExportError("github.db no tiene digests guardados")
        planned: list[dict[str, Any]] = []
        for repo in repos:
            real_label = _repo_label(repo)
            display = (masked_label(real_label, True)
                       if hide_project_names else real_label)
            for value in dates:
                try:
                    rows = _digest_rows(conn, repo["id"], value, period)
                except sqlite3.Error as exc:
                    raise ExportError(
                        f"github.db no se pudo leer: {exc}") from None
                if rows:
                    planned.append({
                        "repo": repo, "real_label": real_label,
                        "display": display, "date": value, "rows": rows,
                    })
    finally:
        conn.close()

    from hub import __version__ as moolmesh_version
    exported_at = _utc_now(now)
    written = unchanged = skipped_level = 0
    entries: list[dict[str, Any]] = []
    total = len(planned)
    out_root = Path(out_dir)
    for index, entry in enumerate(planned, 1):
        candidates = [r for r in entry["rows"]
                      if r["level"] >= min_level]
        if not candidates:
            skipped_level += 1
            entries.append({
                "repo": entry["display"], "date": entry["date"],
                "period": period, "status": "skip_level",
                "level": max(r["level"] for r in entry["rows"]),
            })
            emit_out(
                f"[{index}/{total}] {entry['display']} {entry['date']} "
                f"{period} → skip (nivel < {min_level})")
            continue
        chosen = max(candidates, key=lambda r: r["level"])
        digest = chosen["content"]
        level = chosen["level"]
        narrative = _narrative_for(digest)
        figures = build_figures(digest.get("stats"))
        generated_at = (digest.get("generated_at")
                        if isinstance(digest.get("generated_at"), str)
                        and digest.get("generated_at")
                        else str(chosen["created_at"] or ""))
        def _doc_for(stamp: str) -> dict[str, Any]:
            return build_document(
                repo=entry["real_label"], period=period,
                date_value=entry["date"], level=level, narrative=narrative,
                figures=figures, generated_at=generated_at,
                exported_at=stamp, moolmesh_version=moolmesh_version,
                hide_project_names=hide_project_names,
                real_repo_label=entry["real_label"])

        slug = repo_slug(entry["real_label"], hide=hide_project_names)
        directory = out_root / slug
        base = f"{period}-{entry['date']}"
        json_path = directory / f"{base}.json"
        md_path = directory / f"{base}.md"

        doc = _doc_for(exported_at)
        payload_hash = content_hash(doc)
        existing_json = _existing_json_payload(json_path)
        try:
            existing_md = md_path.read_text(encoding="utf-8")
        except OSError:
            existing_md = None
        json_content_same = (existing_json is not None
                             and content_hash(existing_json) == payload_hash)
        md_content_same = (existing_md is not None
                           and _md_comparable(existing_md)
                           == _md_comparable(render_markdown(doc)))
        json_exported = (_existing_exported_at(existing_json)
                         if json_content_same else None)
        md_exported = _md_exported_at(existing_md) if md_content_same else None
        if json_content_same and json_exported:
            chosen_exported = json_exported
        elif md_content_same and md_exported:
            chosen_exported = md_exported
        else:
            chosen_exported = exported_at
        if chosen_exported != exported_at:
            doc = _doc_for(chosen_exported)
        json_text = dumps(doc)
        md_text = render_markdown(doc)
        json_same = json_content_same and json_exported == chosen_exported
        md_same = md_content_same and md_exported == chosen_exported

        if json_same and md_same:
            unchanged += 1
            entries.append({
                "repo": entry["display"], "date": entry["date"],
                "period": period, "status": "unchanged", "level": level,
            })
            emit_out(
                f"[{index}/{total}] {entry['display']} {entry['date']} "
                f"{period} → sin cambios (nivel {level})")
            continue
        if not json_same:
            write_atomic_private(json_path, json_text)
        if not md_same:
            write_atomic_private(md_path, md_text)
        written += 1
        entries.append({
            "repo": entry["display"], "date": entry["date"],
            "period": period, "status": "written", "level": level,
        })
        emit_out(
            f"[{index}/{total}] {entry['display']} {entry['date']} "
            f"{period} → escrito (nivel {level})")

    emit_out(
        f"Resumen: escritos={written}, sin cambios={unchanged}, "
        f"salteados por nivel={skipped_level}, total={total}")
    return {
        "total": total, "written": written, "unchanged": unchanged,
        "skipped_level": skipped_level, "entries": entries,
        "range": {"since": start, "until": end}, "period": period,
    }
