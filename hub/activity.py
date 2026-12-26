"""Versioned activity export — ``activity.v1`` over ``github.db`` (E20 change 5).

One deterministic JSON document with the coordination data the sentinel needs
(direction, flow, who works on what) on top of what ``snapshot.v1`` already
exports (period counts and merged-PR stats):

- ``elements``: issues and PRs active in the period (state, dates, author,
  labels, milestone; PR stats and closing references when cached);
- ``board``: current Projects v2 cards of those elements with every field
  value and type (E19 change 1);
- ``references``: links extracted from title/body/comments and the API
  (E19 change 2);
- ``events``: timeline status history (E19 change 3).

Read-only: ``github.db`` is opened ``mode=ro``; no GitHub API call, no
migration. ``snapshot.v1`` is untouched. Contract:
``docs/schema/activity.v1.md``; ``schema`` is ``activity.v1`` and
``schema_version`` follows the same additive-minor rule.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import date, timezone
from pathlib import Path
from typing import Any

from hub import localtime

SCHEMA = "activity.v1"
SCHEMA_VERSION = "1.1"
KIND = "moolmesh.activity"

EXIT_CODES = {"bad_args": 2, "not_registered": 1, "no_data": 1,
              "incomplete": 3}
REFERENCE_SOURCES = ("title", "body", "comment", "api")


def parse_reference_sources(value: Any) -> set[str] | None:
    """Normalize ``--reference-sources`` (comma list or list) or raise.

    ``None`` and an empty value mean every source (the default contract).
    Each token must be one of ``title``, ``body``, ``comment`` or ``api``.
    """
    if value is None:
        return None
    if isinstance(value, str):
        raw = value.split(",")
    else:
        try:
            raw = []
            for item in value:
                if item is None:
                    continue
                raw.extend(str(item).split(","))
        except TypeError:
            raw = [str(value)]
    chosen: set[str] = set()
    for token in raw:
        name = str(token).strip().lower()
        if not name:
            continue
        if name not in REFERENCE_SOURCES:
            raise ActivityError(
                "bad_args",
                "reference sources must be a comma-separated list of "
                f"{', '.join(REFERENCE_SOURCES)} (got {name!r})")
        chosen.add(name)
    return chosen or None


class ActivityError(Exception):
    """An activity export that cannot be built; ``reason`` is a stable token."""

    def __init__(self, reason: str, message: str, **detail: Any):
        super().__init__(message)
        self.reason = reason
        self.detail = detail

    @property
    def exit_code(self) -> int:
        return EXIT_CODES.get(self.reason, 1)

    def as_dict(self) -> dict[str, Any]:
        return {"error": str(self), "reason": self.reason, **self.detail}


def _parse_day(value: str, name: str) -> str:
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise ActivityError(
            "bad_args",
            f"--{name} must be a date YYYY-MM-DD (got {value!r})") from None


def _utc_z(value: Any) -> str | None:
    """Stored timestamp (system-local naive or aware) → ``YYYY-MM-DDTHH:MM:SSZ``."""
    dt = localtime.to_aware(value)
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _org_of(owner: str, config: Any) -> str:
    """Same owner→client-alias rule as snapshot.v1's ``org``."""
    try:
        aliases = config.effective_owner_aliases() if config is not None else {}
    except Exception:  # noqa: BLE001 — a bad registry must not break the export
        aliases = {}
    norm = {str(k).strip().lower(): v for k, v in (aliases or {}).items()}
    return norm.get(owner.lower(), owner)


def event_key(event_type: Any, field: Any, old_value: Any, new_value: Any,
              actor: Any, occurred_at: Any, project_id: Any) -> str:
    """Stable id across sources: ``k:<sha1>`` of the canonical event fields.

    The same event read from GitHub's REST timeline (numeric ``event_id``)
    and from GraphQL (node id) produces the same key, so two sources can
    match/dedupe without depending on the source-specific ``event_id``.
    """
    payload = [
        str(event_type or ""),
        str(field or ""),
        None if old_value is None else str(old_value),
        None if new_value is None else str(new_value),
        None if actor is None else str(actor),
        str(occurred_at or ""),
        str(project_id or ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "k:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return []
    if not isinstance(value, list):
        return []
    return sorted(str(item) for item in value if item is not None)


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}


def _load_repo(conn: sqlite3.Connection, row: sqlite3.Row,
               tables: set[str], zone: Any, since: str, until: str,
               allow_incomplete: bool, config: Any,
               reference_sources: set[str] | None = None) -> dict[str, Any]:
    repo_id = int(row["id"])
    owner, name = str(row["owner"]), str(row["repo_name"])
    label = f"{owner}/{name}"
    kind = "board" if str(row["kind"] or "code").lower() == "board" else "code"
    notes: list[str] = []

    last_sync = localtime.to_aware(row["last_sync"]) if row["last_sync"] else None
    _, period_end = localtime.day_bounds(since, until, zone)
    complete = last_sync is not None and last_sync >= period_end
    freshness: dict[str, Any] = {"complete": complete}
    if not complete:
        freshness["last_github_sync_at"] = _utc_z(last_sync) if last_sync else None
        msg = (f"the last GitHub sync of {label} "
               f"({freshness['last_github_sync_at'] or 'never'}) does not cover "
               f"the period up to {until}")
        if not allow_incomplete:
            raise ActivityError("incomplete", msg, repo=label,
                                last_github_sync_at=freshness["last_github_sync_at"],
                                until=until)
        notes.append(msg)

    issue_rows = conn.execute(
        """SELECT number, title, state, author, assignees, labels,
                  milestone_number, created_at, updated_at, closed_at,
                  is_pull_request, pr_state, pr_merged_at
           FROM github_issues WHERE repo_id = ? ORDER BY number""",
        (repo_id,)).fetchall()

    event_rows: list[sqlite3.Row] = []
    if "github_issue_events" in tables:
        event_cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_issue_events)")}
        pid_expr = ("project_id" if "project_id" in event_cols else "''")
        src_expr = ("source" if "source" in event_cols else "'timeline'")
        event_rows = conn.execute(
            f"""SELECT item_number, event_id, event_type, field, old_value,
                       new_value, actor, occurred_at,
                       {pid_expr} AS project_id, {src_expr} AS source
                FROM github_issue_events WHERE repo_id = ?
                ORDER BY item_number, occurred_at, event_id""",
            (repo_id,)).fetchall()
    project_titles: dict[str, str] = {}
    failed_boards: list[dict[str, Any]] = []
    if "github_projects" in tables:
        try:
            pcols = {r[1] for r in conn.execute(
                "PRAGMA table_info(github_projects)")}
            for pr in conn.execute(
                    """SELECT project_id, title FROM github_projects
                       ORDER BY repo_id, project_id"""):
                project_titles.setdefault(str(pr[0]), pr[1] or "")
            if "read_failures" in pcols:
                fail_cols = {
                    "last_read_error": (
                        "last_read_error" if "last_read_error" in pcols
                        else "''"),
                    "last_failure_at": (
                        "last_failure_at" if "last_failure_at" in pcols
                        else "NULL"),
                    "last_read_ok_at": (
                        "last_read_ok_at" if "last_read_ok_at" in pcols
                        else "NULL"),
                }
                for fp in conn.execute(
                        f"""SELECT project_id, title, read_failures,
                                   {fail_cols['last_read_error']},
                                   {fail_cols['last_failure_at']},
                                   {fail_cols['last_read_ok_at']}
                            FROM github_projects
                            WHERE repo_id = ? AND read_failures > 0
                            ORDER BY project_id""", (repo_id,)):
                    failed_boards.append({
                        "project_id": str(fp[0]),
                        "project": fp[1] or "",
                        "failures": int(fp[2] or 0),
                        "last_error": fp[3] or "",
                        "last_failed_at": _utc_z(fp[4]) if fp[4] else None,
                        "last_read_ok_at": _utc_z(fp[5]) if fp[5] else None,
                    })
        except sqlite3.Error:
            project_titles = {}
            failed_boards = []

    if failed_boards:
        items = []
        for fb in failed_boards:
            note = (f"board {fb['project'] or fb['project_id']} "
                    f"({fb['project_id']}): {fb['failures']} failed read(s)"
                    f" (last: {fb['last_error'] or 'unknown'} at "
                    f"{fb['last_failed_at'] or 'unknown'}); previous cards kept")
            items.append({**fb, "note": note})
            notes.append(note)
        freshness["boards"] = {
            "complete": False,
            "failed": len(items),
            "failures": sum(i["failures"] for i in items),
            "items": items,
        }

    def in_period(ts: Any) -> bool:
        day = localtime.local_day(ts, zone) if ts else None
        return bool(day and since <= day <= until)

    event_elements = {int(ev["item_number"]) for ev in event_rows
                      if in_period(ev["occurred_at"])}
    selected: dict[int, sqlite3.Row] = {}
    for item in issue_rows:
        number = int(item["number"])
        if (number in event_elements
                or in_period(item["created_at"])
                or in_period(item["updated_at"])
                or in_period(item["closed_at"])
                or in_period(item["pr_merged_at"])):
            selected[number] = item
    numbers = sorted(selected)

    milestones: dict[int, sqlite3.Row] = {}
    if "github_milestones" in tables:
        for m in conn.execute(
                """SELECT number, title, state, due_on FROM github_milestones
                   WHERE repo_id = ?""", (repo_id,)):
            milestones[int(m["number"])] = m

    stats: dict[int, sqlite3.Row] = {}
    if "github_pr_stats" in tables:
        for st in conn.execute(
                """SELECT pr_number, additions, deletions, changed_files
                   FROM github_pr_stats WHERE repo_id = ?""", (repo_id,)):
            stats[int(st["pr_number"])] = st

    closes: dict[int, list[str]] = {}
    if "github_pr_closing_refs" in tables:
        for ref in conn.execute(
                """SELECT pr_number, issue_repo, issue_number
                   FROM github_pr_closing_refs WHERE repo_id = ?
                   ORDER BY pr_number, issue_repo, issue_number""", (repo_id,)):
            closes.setdefault(int(ref["pr_number"]), []).append(
                f"{ref['issue_repo']}#{ref['issue_number']}")

    elements: list[dict[str, Any]] = []
    for number in numbers:
        item = selected[number]
        is_pr = bool(item["is_pull_request"])
        milestone = None
        if item["milestone_number"] is not None:
            mn = int(item["milestone_number"])
            m = milestones.get(mn)
            milestone = {
                "number": mn,
                "title": m["title"] if m else None,
                "state": m["state"] if m else None,
                "due_on": m["due_on"] if m else None,
            }
        pr = None
        if is_pr:
            st = stats.get(number)
            pr = {
                "state": item["pr_state"],
                "merged_at": _utc_z(item["pr_merged_at"]),
                "additions": int(st["additions"]) if st else None,
                "deletions": int(st["deletions"]) if st else None,
                "files_changed": int(st["changed_files"]) if st else None,
                "closes": sorted(closes.get(number, [])),
            }
        elements.append({
            "number": number,
            "type": "pull_request" if is_pr else "issue",
            "title": item["title"] or "",
            "state": item["state"] or "",
            "author": item["author"] or "",
            "assignees": _json_list(item["assignees"]),
            "labels": _json_list(item["labels"]),
            "milestone": milestone,
            "created_at": _utc_z(item["created_at"]),
            "updated_at": _utc_z(item["updated_at"]),
            "closed_at": _utc_z(item["closed_at"]),
            "pr": pr,
        })

    board: list[dict[str, Any]] = []
    if "github_project_items" in tables:
        card_cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(github_project_items)")}
        has_project_id = "project_id" in card_cols
        has_content_repo = "content_repo" in card_cols
        field_map: dict[str, list[dict[str, Any]]] = {}
        if "github_project_item_fields" in tables:
            for f in conn.execute(
                    """SELECT item_id, field_name, field_type, value,
                              date_value, number_value, detail_json
                       FROM github_project_item_fields WHERE repo_id = ?
                       ORDER BY item_id, field_name""", (repo_id,)):
                field: dict[str, Any] = {"name": f["field_name"],
                                         "type": f["field_type"]}
                if f["value"] is not None:
                    field["value"] = f["value"]
                if f["date_value"] is not None:
                    field["date"] = f["date_value"]
                if f["number_value"] is not None:
                    field["number"] = f["number_value"]
                if f["detail_json"]:
                    try:
                        field["detail"] = json.loads(f["detail_json"])
                    except (ValueError, TypeError):
                        field["detail"] = {}
                field_map.setdefault(str(f["item_id"]), []).append(field)
        project_expr = "project_id" if has_project_id else "'' AS project_id"
        repo_expr = ("content_repo" if has_content_repo
                     else "'' AS content_repo")
        order = ("COALESCE(project_id, ''), item_id" if has_project_id
                 else "item_id")
        seen_cards: set[tuple[str, str]] = set()
        for card in conn.execute(
                f"""SELECT item_id, {project_expr}, project_title, content_type,
                           content_number, title, status,
                           {repo_expr}
                    FROM github_project_items WHERE repo_id = ?
                    ORDER BY {order}""", (repo_id,)):
            cnum = card["content_number"]
            content_number = int(cnum) if cnum is not None else None
            project_id = card["project_id"] or ""
            card_key = (project_id, str(card["item_id"]))
            if card_key in seen_cards:
                continue
            seen_cards.add(card_key)
            board.append({
                "item_id": card["item_id"],
                "project_id": project_id,
                "project": card["project_title"] or "",
                "content_type": card["content_type"] or "",
                "content_number": content_number,
                "content_repo": card["content_repo"] or "",
                "title": card["title"] or "",
                "status": card["status"],
                "fields": field_map.get(str(card["item_id"]), []),
            })

    references: list[dict[str, Any]] = []
    if "github_references" in tables and numbers:
        wanted_refs = set(numbers)
        for ref in conn.execute(
                """SELECT source_number, source_field, source_id, ref_type,
                          target_repo, target_number, target_code
                   FROM github_references WHERE repo_id = ?
                   ORDER BY source_number, source_field, source_id, ref_type,
                            target_repo, target_number, target_code""",
                (repo_id,)):
            if int(ref["source_number"]) not in wanted_refs:
                continue
            if (reference_sources is not None
                    and str(ref["source_field"] or "").lower()
                    not in reference_sources):
                continue
            references.append({
                "source_number": int(ref["source_number"]),
                "source_field": ref["source_field"],
                "source_id": ref["source_id"],
                "ref_type": ref["ref_type"],
                "target_repo": ref["target_repo"],
                "target_number": int(ref["target_number"]),
                "target_code": ref["target_code"],
            })

    events: list[dict[str, Any]] = []
    wanted_events = set(numbers)
    for ev in event_rows:
        if int(ev["item_number"]) not in wanted_events:
            continue
        project_id = ev["project_id"] or ""
        occurred_at = _utc_z(ev["occurred_at"])
        events.append({
            "item_number": int(ev["item_number"]),
            "event_id": ev["event_id"],
            "event_key": event_key(
                ev["event_type"], ev["field"] or "", ev["old_value"],
                ev["new_value"], ev["actor"], occurred_at, project_id),
            "event_type": ev["event_type"],
            "field": ev["field"] or "",
            "old_value": ev["old_value"],
            "new_value": ev["new_value"],
            "actor": ev["actor"],
            "occurred_at": occurred_at,
            "project_id": project_id,
            "project": project_titles.get(project_id, "") if project_id else "",
            "source": ev["source"] or "timeline",
        })

    return {
        "repo": {
            "id": row["github_id"],
            "label": label,
            "kind": kind,
        },
        "org": _org_of(owner, config),
        "freshness": freshness,
        "elements": elements,
        "board": board,
        "references": references,
        "events": events,
        "notes": notes,
    }


def _repo_rows(conn: sqlite3.Connection, requested: list[str] | None,
               exclusions: Any) -> list[sqlite3.Row]:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
    if not cols:
        raise ActivityError("no_data", "github.db has no GitHub data yet")
    kind = "kind" if "kind" in cols else "'code'"
    gid = "github_id" if "github_id" in cols else "NULL"
    sync = "last_github_sync_at" if "last_github_sync_at" in cols else "NULL"
    select = (f"SELECT id, owner, repo_name, {kind} AS kind, {gid} AS github_id,"
              f" {sync} AS last_sync FROM repos")
    if not requested:
        rows = conn.execute(select + " ORDER BY id").fetchall()
        return [r for r in rows
                if not exclusions.matches(r["owner"], r["repo_name"])]
    out: list[sqlite3.Row] = []
    seen: set[str] = set()
    for spec in requested:
        parts = str(spec or "").strip().split("/")
        if len(parts) != 2 or not all(p.strip() for p in parts):
            raise ActivityError("bad_args",
                                f"invalid repo {spec!r}: use OWNER/NAME")
        owner, name = parts[0].strip(), parts[1].strip()
        key = f"{owner}/{name}".lower()
        if key in seen:
            continue
        seen.add(key)
        if exclusions.matches(owner, name):
            raise ActivityError("not_registered", f"repo not registered: {owner}/{name}")
        row = conn.execute(
            select + " WHERE lower(owner) = lower(?) AND lower(repo_name) = lower(?)"
            " ORDER BY id LIMIT 1", (owner, name)).fetchone()
        if row is None:
            raise ActivityError("not_registered",
                                f"repo not registered: {owner}/{name}")
        out.append(row)
    return out


def build_activity(
    github_db: str | Path,
    since: str,
    until: str,
    *,
    repos: list[str] | None = None,
    allow_incomplete: bool = False,
    tz: Any = localtime.CONFIGURED,
    config: Any = None,
    reference_sources: Any = None,
) -> dict[str, Any]:
    """Build the ``activity.v1`` document for ``since..until`` local days.

    Raises :class:`ActivityError` (reason + exit code). No GitHub API call;
    ``github.db`` is read-only.
    """
    since = _parse_day(since, "since")
    until = _parse_day(until, "until")
    source_filter = parse_reference_sources(reference_sources)
    if since > until:
        raise ActivityError("bad_args",
                            f"--since {since} is after --until {until}")
    if config is None:
        from hub.config import load_config
        config = load_config()
    from hub.config import exclusions_of
    exclusions = exclusions_of(config)
    zone = localtime.user_timezone() if tz is localtime.CONFIGURED else tz
    if not os.path.exists(github_db):
        raise ActivityError(
            "no_data",
            "github.db does not exist: register a repo with mool repo add")
    from hub.sqlite_ro import connect_ro
    conn = connect_ro(github_db)
    conn.row_factory = sqlite3.Row
    try:
        tables = _table_names(conn)
        rows = _repo_rows(conn, repos, exclusions)
        if not rows:
            raise ActivityError("no_data", "no registered repositories to export")
        out_repos = [
            _load_repo(conn, row, tables, zone, since, until,
                       allow_incomplete, config, source_filter)
            for row in rows
        ]
    except sqlite3.Error as exc:
        raise ActivityError("no_data", f"github.db could not be read ({exc})") from None
    finally:
        conn.close()
    out_repos.sort(key=lambda r: (r["repo"]["id"] if r["repo"]["id"] is not None else -1,
                                  r["repo"]["label"].lower()))
    # Cards are unique document-wide by (project_id, item_id): a project linked
    # to several repos is stored under each and used to repeat its cards.
    seen_cards: set[tuple[str, str]] = set()
    for repo_doc in out_repos:
        unique: list[dict[str, Any]] = []
        for card in repo_doc.get("board", []):
            key = (str(card.get("project_id") or ""),
                   str(card.get("item_id") or ""))
            if key in seen_cards:
                continue
            seen_cards.add(key)
            unique.append(card)
        repo_doc["board"] = unique
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "timezone": localtime.zone_label(zone),
        "period": {
            "start": since,
            "end": until,
            "days": (date.fromisoformat(until) - date.fromisoformat(since)).days + 1,
        },
        "repos": out_repos,
    }


def mask_activity_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Mask visible repo/org/board/close-target labels under hide_project_names."""
    from hub.config import masked_label
    for repo in doc.get("repos", []):
        meta = repo.get("repo") or {}
        raw_label = meta.get("label") or ""
        masked = masked_label(raw_label, True)
        meta["label"] = masked
        if repo.get("org"):
            repo["org"] = masked_label(repo["org"], True)
        for card in repo.get("board", []):
            card["project"] = masked_label(card.get("project") or "", True)
            if card.get("content_repo"):
                card["content_repo"] = masked_label(card["content_repo"], True)
        for event in repo.get("events", []):
            if event.get("project"):
                event["project"] = masked_label(event["project"], True)
        for ref in repo.get("references", []):
            if ref.get("target_repo"):
                ref["target_repo"] = masked_label(ref["target_repo"], True)
        for el in repo.get("elements", []):
            pr = el.get("pr")
            if pr and pr.get("closes"):
                closes = []
                for item in pr["closes"]:
                    text = str(item)
                    if "#" in text:
                        rp, num = text.rsplit("#", 1)
                        text = f"{masked_label(rp, True)}#{num}"
                    closes.append(text)
                pr["closes"] = closes
        notes = repo.get("notes") or []
        for i, note in enumerate(notes):
            text = str(note)
            if raw_label:
                text = text.replace(raw_label, masked)
            notes[i] = text
    return doc


def dumps(doc: dict[str, Any]) -> str:
    """Canonical text: sorted keys, 2-space indent, UTF-8, trailing newline."""
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
