"""Read-only Coordination dashboard payloads (boards, overdue, history, refs).

The screen at ``/coordination`` and its JSON API ``/api/coordination/*`` read
only what the read-only coordination MCP readers already read
(``_get_github_projects``, ``_get_github_references``,
``_get_github_issue_events`` and ``_get_activity``) over ``github.db``. No new
SQL, no writes, no events.db, no network.

Privacy: every tool runs with ``hide_project_names`` applied (repo/owner/board
labels masked with ``masked_label``), and when ``[team] per_contributor`` is
off, people are never exposed: actors/authors/assignees come out as the
generic ``persona`` (or empty). Excluded repos never leave the tools.

An absent, unmigrated or empty ``github.db`` returns empty lists plus a
``reason`` (HTTP 200); invalid query parameters return HTTP 400 like
``/api/tmux``.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl

from hub import localtime

DEFAULT_DAYS = 30
MAX_DAYS = 365
ACCEPTED_PARAMS = ("repo", "owner", "board", "days")
SECTION_KEYS = ("boards", "overdue", "history", "references", "epics",
                "activity")
CLOSED_STATUSES = {
    "done", "closed", "complete", "completed", "completado", "completada",
    "cerrado", "cerrada", "hecho", "hecha",
}
PERSONA = "persona"
MAX_HISTORY = 200
PAGE = 500
MAX_PAGES = 40


def _error(message: str, param: str, accepted: list[str] | None = None) -> dict:
    return {"error": message, "param": param,
            "accepted": list(accepted or ACCEPTED_PARAMS)}


def _per_contributor_enabled() -> bool:
    try:
        from hub.config import load_config
        return bool(getattr(load_config(), "per_contributor", False))
    except Exception:  # noqa: BLE001 — privacy default is off: mask people
        return False


def parse_coordination_query(query: str) -> tuple[dict[str, Any] | None,
                                                   dict[str, Any] | None]:
    """Parse ``repo``, ``owner``, ``board`` and ``days`` from a query string.

    Returns ``(filters, None)`` on success and ``(None, error_dict)`` with
    ``error``, ``param`` and ``accepted`` for a 400 response on unknown,
    repeated, conflicting or malformed parameters. ``repo`` and ``owner`` are
    alternatives: sending both is an error.
    """
    pairs = parse_qsl((query or "").lstrip("?"), keep_blank_values=True)
    seen: dict[str, list[str]] = {}
    for key, value in pairs:
        if key not in ACCEPTED_PARAMS:
            return None, _error(
                f"unknown query parameter '{key}'; accepted: "
                f"{', '.join(ACCEPTED_PARAMS)}", key)
        seen.setdefault(key, []).append(value)
    result: dict[str, Any] = {"repo": None, "owner": None, "board": None,
                              "days": DEFAULT_DAYS}
    for key, values in seen.items():
        cleaned = [v.strip() for v in values]
        if len(set(cleaned)) > 1:
            return None, _error(
                f"conflicting values for repeated parameter '{key}'", key)
        result[key] = cleaned[0]
    repo = result["repo"]
    if repo is not None:
        if repo == "":
            return None, _error("repo must be OWNER/NAME", "repo",
                                ["OWNER/NAME"])
        parts = repo.split("/")
        if len(parts) != 2 or not all(p.strip() for p in parts):
            return None, _error(
                f"invalid repo {repo!r}; use OWNER/NAME", "repo",
                ["OWNER/NAME"])
    owner = result["owner"]
    if owner is not None:
        if owner == "" or "/" in owner:
            return None, _error(
                f"invalid owner {owner!r}; use a single owner name", "owner",
                ["OWNER"])
    if repo is not None and owner is not None:
        return None, _error("repo and owner are mutually exclusive", "owner",
                            ["repo | owner"])
    board = result["board"]
    if board is not None and board == "":
        return None, _error("board must be a project id", "board",
                            ["PROJECT_ID"])
    days_raw = result["days"]
    if isinstance(days_raw, str):
        try:
            days = int(days_raw.strip())
        except (TypeError, ValueError):
            return None, _error(
                f"days must be an integer 1-{MAX_DAYS} (got {days_raw!r})",
                "days", [f"1-{MAX_DAYS}"])
    else:
        days = int(days_raw)
    if days < 1 or days > MAX_DAYS:
        return None, _error(
            f"days must be between 1 and {MAX_DAYS} (got {days})", "days",
            [f"1-{MAX_DAYS}"])
    result["days"] = days
    return result, None


def _mask(text: str | None, hide: bool) -> str | None:
    from hub.config import masked_label
    if text is None:
        return None
    return masked_label(text, hide)


def _sanitize(text: Any, raws: list[str], hide: bool) -> Any:
    if not text or not hide:
        return text
    out = str(text)
    for raw in sorted({r for r in raws if r}, key=len, reverse=True):
        out = out.replace(raw, _mask(raw, True) or "")
    return out


def _norm_type(value: Any) -> str | None:
    if not value:
        return None
    v = str(value).strip().lower().replace("_", "").replace(" ", "")
    if v in ("pullrequest", "pr"):
        return "pull_request"
    if v == "issue":
        return "issue"
    return v or None


DATE_NEGATIVE = ("start", "inicio", "begin", "cread", "created",
                 "cerrad", "closed", "complet", "done")
DATE_COMMITTED = ("compromet", "venc", "due", "target", "deadline",
                  "fecha", "entrega", "limit", "límite", "limite",
                  "objetivo")


def _committed_date_field(name: Any) -> int | None:
    """Rank a board date field: 1 committed/due, 0 other/when, None ignore.

    Boards carry several date fields (start, target, closed, ...); overdue
    must use the committed/due date, never the start or closing date.
    """
    lowered = str(name or "").strip().lower()
    if not lowered or any(word in lowered for word in DATE_NEGATIVE):
        return None
    if any(word in lowered for word in DATE_COMMITTED):
        return 1
    return 0


def _date_of(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError):
        return None


def _all_projects(github_db: str, *, repo: str | None, owner: str | None,
                  board: str | None, hide: bool):
    """Every matching project and card, paginating the tool's card pages."""
    from hub.mcp_server import _get_github_projects
    projects: dict[tuple[str, str], dict[str, Any]] = {}
    cards: list[dict[str, Any]] = []
    reason = None
    total_cards = 0
    offset = 0
    for page in range(MAX_PAGES):
        res = _get_github_projects(
            github_db, repo=repo, project_id=board, owner=owner,
            limit=PAGE, offset=offset, hide=hide)
        if page == 0:
            reason = res.get("reason")
        for proj in res.get("projects") or []:
            projects[(proj.get("repo", ""), proj.get("project_id", ""))] = proj
        cards.extend(res.get("cards") or [])
        total_cards = int(res.get("total") or total_cards)
        nxt = res.get("next_offset")
        if not res.get("has_more") or nxt is None or nxt <= offset:
            break
        offset = int(nxt)
    return list(projects.values()), cards, reason, total_cards


def _references_for_filter(github_db: str, *, repo: str | None,
                           owner_raws: list[str] | None, hide: bool):
    """Displayed references (capped) plus the total count.

    The tool caps ``limit`` at 500 and re-reads the table for every page, so
    the screen shows the first page and reports the real total. For an owner
    filter the per-repo totals are summed and the first page of each repo is
    merged up to one page.
    """
    from hub.mcp_server import _get_github_references
    if owner_raws is not None:
        refs: list[dict[str, Any]] = []
        total = 0
        reason = None
        for raw in owner_raws:
            res = _get_github_references(
                github_db, repo=raw, limit=PAGE, hide=hide)
            total += int(res.get("total") or 0)
            if len(refs) < PAGE:
                refs.extend((res.get("references") or [])[:PAGE - len(refs)])
            if reason is None:
                reason = res.get("reason")
        return refs, total, reason
    res = _get_github_references(
        github_db, repo=repo, limit=PAGE, hide=hide)
    return (res.get("references") or [], int(res.get("total") or 0),
            res.get("reason"))


def _all_sub_issue_references(github_db: str, *, repo: str | None,
                              hide: bool) -> list[dict[str, Any]]:
    """Every ``sub_issue`` reference (SQL-filtered by type, cheap to page)."""
    from hub.mcp_server import _get_github_references
    refs: list[dict[str, Any]] = []
    offset = 0
    for _page in range(MAX_PAGES):
        res = _get_github_references(
            github_db, repo=repo, ref_type="sub_issue", limit=PAGE,
            offset=offset, hide=hide)
        refs.extend(res.get("references") or [])
        nxt = res.get("next_offset")
        if not res.get("has_more") or nxt is None or nxt <= offset:
            break
        offset = int(nxt)
    return refs


def _recent_events(github_db: str, *, repo: str | None, since: str,
                   until: str, hide: bool):
    """Every event in the window: the tool pages by repo/issue, not by time."""
    from hub.mcp_server import _get_github_issue_events
    events: list[dict[str, Any]] = []
    total = 0
    reason = None
    offset = 0
    for page in range(MAX_PAGES):
        res = _get_github_issue_events(
            github_db, repo=repo, since=since, until=until, hide=hide,
            limit=PAGE, offset=offset)
        if page == 0:
            total = int(res.get("total") or 0)
            reason = res.get("reason")
        events.extend(res.get("events") or [])
        nxt = res.get("next_offset")
        if not res.get("has_more") or nxt is None or nxt <= offset:
            break
        offset = int(nxt)
    return events, total, reason


def _list_boards(projects: list[dict[str, Any]],
                 cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for card in cards:
        key = (card.get("repo", ""), card.get("project_id", ""))
        by_key.setdefault(key, []).append(card)
    boards: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    ordered = sorted(projects, key=lambda p: (
        str(p.get("repo", "")).lower(),
        int(p["number"]) if isinstance(p.get("number"), int) else 0,
        str(p.get("project_id", ""))))
    for project in ordered:
        key = (project.get("repo", ""), project.get("project_id", ""))
        seen.add(key)
        item = dict(project)
        item["cards"] = by_key.get(key, [])
        boards.append(item)
    for key, items in by_key.items():
        if key in seen:
            continue
        first_card = items[0] if items else {}
        boards.append({
            "repo": key[0], "project_id": key[1], "owner": "",
            "number": None, "title": first_card.get("project", ""),
            "synced_at": "", "cards": items,
        })
    return boards


def _trim_activity(doc: dict[str, Any], *, raw_repos: list[str] | None,
                   hide: bool, per_contributor: bool,
                   raws: list[str]) -> dict[str, Any]:
    """The activity.v1 document restricted to the filter, masked, trimmed."""
    from hub.mcp_server import _mask_activity_document
    out = {
        "schema": doc.get("schema"),
        "schema_version": doc.get("schema_version"),
        "kind": doc.get("kind"),
        "timezone": doc.get("timezone"),
        "period": doc.get("period"),
        "reason": _sanitize(doc.get("reason"), raws, hide),
        "note": _sanitize(doc.get("note"), raws, hide),
        "repos": [],
    }
    allowed = None
    if raw_repos is not None:
        allowed = {r.lower() for r in raw_repos}
    for repo_doc in doc.get("repos") or []:
        raw_label = (repo_doc.get("repo") or {}).get("label") or ""
        if allowed is not None and raw_label.lower() not in allowed:
            continue
        copied = {
            "repo": dict(repo_doc.get("repo") or {}),
            "org": repo_doc.get("org"),
            "freshness": repo_doc.get("freshness"),
            "notes": list(repo_doc.get("notes") or []),
            "elements": copy.deepcopy(repo_doc.get("elements") or []),
            "board": [],
            "references": [],
        }
        out["repos"].append(copied)
    if hide:
        _mask_activity_document(out)
        out["note"] = _sanitize(out.get("note"), raws, True)
        out["reason"] = _sanitize(out.get("reason"), raws, True)
    if not per_contributor:
        for repo_doc in out["repos"]:
            for el in repo_doc.get("elements") or []:
                el["author"] = PERSONA if el.get("author") else ""
                el["assignees"] = ([PERSONA] if el.get("assignees") else [])
    for repo_doc in out["repos"]:
        repo_doc.pop("board", None)
        repo_doc.pop("references", None)
    return out


def _child_state(github_db: str, *, child_repo: str, number: int,
                 state_map: dict[tuple[str, int], dict[str, Any]],
                 card_by_num: dict[tuple[str, int], dict[str, Any]],
                 raw_by_masked: dict[str, str], hide: bool, cache: dict,
                 ) -> tuple[str, str]:
    from hub.mcp_server import _get_github_issue_events
    key = (child_repo, int(number))
    if key in cache:
        return cache[key]
    element = state_map.get(key)
    if element is not None:
        val = (element.get("state") or "open",
               element.get("title") or "")
        cache[key] = val
        return val
    raw_repo = raw_by_masked.get(child_repo)
    if raw_repo:
        res = _get_github_issue_events(
            github_db, repo=raw_repo, issue_number=int(number),
            hide=hide, limit=PAGE)
        state = None
        for event in res.get("events") or []:
            kind = (event.get("event_type") or "").lower()
            if kind == "closed":
                state = "closed"
            elif kind == "reopened":
                state = "open"
        if state is not None:
            card = card_by_num.get(key) or {}
            val = (state, card.get("title") or "")
            cache[key] = val
            return val
    card = card_by_num.get(key)
    if card is not None:
        status = str(card.get("status") or "").strip().lower()
        state = "closed" if status in CLOSED_STATUSES else "open"
        val = (state, card.get("title") or "")
        cache[key] = val
        return val
    val = ("open", "")
    cache[key] = val
    return val


def build_coordination(github_db: str, filters: dict[str, Any], *,
                       today: date | None = None, hide: bool | None = None,
                       per_contributor: bool | None = None,
                       now: datetime | None = None) -> dict[str, Any]:
    """Build the read-only Coordination overview payload for ``filters``."""
    from hub.mcp_server import _get_activity, _hide_project_names
    from hub.config import masked_label

    hide = _hide_project_names() if hide is None else bool(hide)
    if per_contributor is None:
        per_contributor = _per_contributor_enabled()
    today = today or date.today()
    days = int(filters.get("days") or DEFAULT_DAYS)
    since_day = today - timedelta(days=days - 1)
    since, until = since_day.isoformat(), today.isoformat()
    repo_filter = filters.get("repo")
    owner_filter = filters.get("owner")
    board_filter = filters.get("board")
    raws = [r for r in (repo_filter, owner_filter) if r]

    # Raw read-only activity first: a wide read gives every cached element
    # its state/type/title (overdue, epics, reference relation) and enumerates
    # every registered repo so an owner filter works over all of them, never
    # duplicating SQL. The narrower windowed read is what the API displays.
    state_activity = _get_activity(
        github_db, "1970-01-01", until, allow_incomplete=True, hide=False)
    raw_activity = _get_activity(
        github_db, since, until, allow_incomplete=True, hide=False)
    raw_repos = [str((r.get("repo") or {}).get("label") or "")
                 for r in state_activity.get("repos") or []]
    raw_repos = [r for r in raw_repos if r]
    raw_by_masked = {masked_label(r, hide): r for r in raw_repos}

    if repo_filter:
        selected_raw = [r for r in raw_repos
                        if r.lower() == repo_filter.lower()]
    elif owner_filter:
        selected_raw = [r for r in raw_repos
                        if r.split("/", 1)[0].lower() == owner_filter.lower()]
    else:
        selected_raw = list(raw_repos)
    selected_masked = {masked_label(r, hide) for r in selected_raw}

    # Boards and their cards.
    projects, cards, boards_reason, _total_cards = _all_projects(
        github_db, repo=repo_filter, owner=owner_filter,
        board=board_filter, hide=hide)
    boards = _list_boards(projects, cards)
    cards_total = len(cards)
    from hub.mcp_server import _get_github_projects
    try:
        available_res = _get_github_projects(
            github_db, repo=repo_filter, owner=owner_filter, hide=hide,
            limit=1)
        available_boards = list(available_res.get("projects") or [])
    except Exception:  # noqa: BLE001 — optional selector list
        available_boards = []
    available_boards = sorted(
        available_boards,
        key=lambda p: (str(p.get("repo", "")).lower(),
                       int(p["number"]) if isinstance(p.get("number"), int)
                       else 0, str(p.get("project_id", ""))))

    # State lookup from the wide raw activity document (masked keys).
    state_map: dict[tuple[str, int], dict[str, Any]] = {}
    for repo_doc in state_activity.get("repos") or []:
        raw_label = (repo_doc.get("repo") or {}).get("label") or ""
        out_label = masked_label(raw_label, hide)
        for el in repo_doc.get("elements") or []:
            try:
                number = int(el.get("number"))
            except (TypeError, ValueError):
                continue
            state_map[(out_label, number)] = el
    card_by_num: dict[tuple[str, int], dict[str, Any]] = {}
    card_types: dict[tuple[str, int], str] = {}
    for card in cards:
        number = card.get("content_number")
        if number is None:
            continue
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        key = (card.get("repo", ""), number)
        card_by_num.setdefault(key, card)
        kind = _norm_type(card.get("content_type"))
        if kind:
            card_types[key] = kind

    def type_of(repo_label: str, number: Any) -> str | None:
        if number is None:
            return None
        try:
            key = (repo_label, int(number))
        except (TypeError, ValueError):
            return None
        el = state_map.get(key)
        if el is not None:
            kind = _norm_type(el.get("type"))
            if kind:
                return kind
        return card_types.get(key)

    # Overdue: cards with a past date field that are still open, plus open
    # issues whose milestone due date is past (from activity.v1 elements).
    overdue: list[dict[str, Any]] = []
    overdue_keys: set[tuple[str, int]] = set()
    for board in boards:
        for card in board.get("cards") or []:
            number = card.get("content_number")
            try:
                number_int = int(number) if number is not None else None
            except (TypeError, ValueError):
                number_int = None
            candidates: list[tuple[int, date, dict[str, Any]]] = []
            for field in card.get("fields") or []:
                if str(field.get("type") or "").lower() != "date":
                    continue
                rank = _committed_date_field(field.get("name"))
                if rank is None:
                    continue
                due = _date_of(field.get("date") or field.get("value"))
                if due is not None and due < today:
                    candidates.append((rank, due, field))
            if not candidates:
                continue
            best_rank = max(item[0] for item in candidates)
            committed = [item for item in candidates
                         if item[0] == best_rank]
            committed.sort(key=lambda item: item[1])
            _rank, due, field = committed[0]
            key = (card.get("repo", ""), number_int)
            element = state_map.get(key) if number_int is not None else None
            if element is not None:
                is_open = (str(element.get("state") or "").lower() == "open")
            else:
                status = str(card.get("status") or "").strip().lower()
                is_open = status not in CLOSED_STATUSES
            if not is_open:
                continue
            overdue.append({
                "kind": "card",
                "repo": card.get("repo", ""),
                "project_id": card.get("project_id", ""),
                "project": card.get("project", ""),
                "item_id": card.get("item_id", ""),
                "content_type": card.get("content_type", ""),
                "number": number_int,
                "title": card.get("title", ""),
                "due": due.isoformat(),
                "field": field.get("name", ""),
                "status": card.get("status"),
            })
            if number_int is not None:
                overdue_keys.add(key)
    restrict_repos = bool(repo_filter or owner_filter)
    allowed_raw = set(selected_raw)
    for repo_doc in state_activity.get("repos") or []:
        raw_label = (repo_doc.get("repo") or {}).get("label") or ""
        out_label = masked_label(raw_label, hide)
        if restrict_repos and raw_label not in allowed_raw:
            continue
        for el in repo_doc.get("elements") or []:
            if _norm_type(el.get("type")) != "issue":
                continue
            if str(el.get("state") or "").lower() != "open":
                continue
            milestone = el.get("milestone") or {}
            due = _date_of(milestone.get("due_on"))
            if due is None or due >= today:
                continue
            try:
                number_int = int(el.get("number"))
            except (TypeError, ValueError):
                continue
            if (out_label, number_int) in overdue_keys:
                continue
            overdue.append({
                "kind": "issue",
                "repo": out_label,
                "project_id": "",
                "project": "",
                "item_id": "",
                "content_type": "Issue",
                "number": number_int,
                "title": el.get("title") or "",
                "due": due.isoformat(),
                "field": "milestone",
                "milestone": milestone.get("title") or "",
                "status": "open",
            })
    overdue.sort(key=lambda item: (item["due"], item["repo"],
                                   item["number"] if item["number"] is not None
                                   else 0, item["kind"]))

    # Status history (newest first within the day window).
    history_reason = None
    history_total = 0
    raw_events: list[dict[str, Any]] = []
    if owner_filter:
        for raw_repo in selected_raw:
            evs, total, reason = _recent_events(
                github_db, repo=raw_repo, since=since, until=until, hide=hide)
            raw_events.extend(evs)
            history_total += total
            if history_reason is None:
                history_reason = reason
        if not selected_raw:
            history_reason = "no repositories match the owner filter"
    else:
        evs, history_total, history_reason = _recent_events(
            github_db, repo=repo_filter, since=since, until=until, hide=hide)
        raw_events = evs
    raw_events.sort(key=lambda e: (str(e.get("occurred_at") or ""),
                                   str(e.get("event_id") or "")), reverse=True)
    history: list[dict[str, Any]] = []
    for ev in raw_events[:MAX_HISTORY]:
        item = dict(ev)
        actor = item.get("actor")
        if not per_contributor:
            item["actor"] = PERSONA if actor else ""
        element = state_map.get((item.get("repo", ""),
                                 int(item.get("item_number") or 0)))
        item["title"] = (element.get("title") or "") if element else ""
        history.append(item)

    # Extracted references (PR -> issue, issue -> issue, cross-repo, ...).
    refs_reason = None
    refs_total = 0
    if owner_filter:
        raw_refs, refs_total, refs_reason = _references_for_filter(
            github_db, repo=None, owner_raws=selected_raw, hide=hide)
        if not selected_raw:
            refs_reason = "no repositories match the owner filter"
    else:
        raw_refs, refs_total, refs_reason = _references_for_filter(
            github_db, repo=repo_filter, owner_raws=None, hide=hide)
    references: list[dict[str, Any]] = []
    for ref in raw_refs:
        item = dict(ref)
        source_type = type_of(item.get("repo", ""),
                              item.get("source_number"))
        target_type = type_of(item.get("target_repo", ""),
                              item.get("target_number"))
        item["source_type"] = source_type
        item["target_type"] = target_type
        if source_type == "pull_request" and target_type in ("issue", None):
            relation = "pr_to_issue"
        elif source_type == "issue" and target_type in ("issue", None):
            relation = "issue_to_issue"
        elif item.get("ref_type") == "closing":
            relation = "pr_to_issue"
        else:
            relation = "other"
        item["relation"] = relation
        references.append(item)

    # Epics: parent -> sub-issues with closed/total progress.
    if owner_filter:
        epic_refs = [r for r in _all_sub_issue_references(
            github_db, repo=None, hide=hide) if r.get("repo") in selected_masked]
    else:
        epic_refs = _all_sub_issue_references(
            github_db, repo=repo_filter, hide=hide)
    epic_groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for ref in epic_refs:
        if ref.get("ref_type") != "sub_issue":
            continue
        try:
            source_number = int(ref.get("source_number"))
        except (TypeError, ValueError):
            continue
        epic_groups.setdefault((ref.get("repo", ""), source_number),
                               []).append(ref)
    epics: list[dict[str, Any]] = []
    child_cache: dict[tuple[str, int], tuple[str, str]] = {}
    for (epic_repo, parent_number), group in sorted(epic_groups.items()):
        children: list[dict[str, Any]] = []
        seen_children: set[tuple[str, int]] = set()
        closed_count = 0
        for ref in group:
            try:
                child_number = int(ref.get("target_number"))
            except (TypeError, ValueError):
                continue
            child_repo = ref.get("target_repo") or epic_repo
            child_key = (child_repo, child_number)
            if child_key in seen_children:
                continue
            seen_children.add(child_key)
            state, title = _child_state(
                github_db, child_repo=child_repo, number=child_number,
                state_map=state_map, card_by_num=card_by_num,
                raw_by_masked=raw_by_masked, hide=hide, cache=child_cache)
            if state == "closed":
                closed_count += 1
            children.append({
                "repo": child_repo,
                "number": child_number,
                "title": title,
                "state": state,
                "closed": state == "closed",
            })
        element = state_map.get((epic_repo, parent_number))
        parent_title = (element.get("title") if element else "") or ""
        if not parent_title:
            card = card_by_num.get((epic_repo, parent_number))
            parent_title = (card.get("title") or "") if card else ""
        total = len(children)
        epics.append({
            "repo": epic_repo,
            "parent_number": parent_number,
            "parent_title": parent_title,
            "total": total,
            "closed": closed_count,
            "open": total - closed_count,
            "progress": round(closed_count / total, 4) if total else 0.0,
            "children": children,
        })

    activity = _trim_activity(
        raw_activity, raw_repos=selected_raw, hide=hide,
        per_contributor=per_contributor, raws=raws)

    reasons = {}
    if not boards:
        reasons["boards"] = _sanitize(boards_reason, raws, hide)
    if not history:
        reasons["history"] = _sanitize(history_reason, raws, hide)
    if not references:
        reasons["references"] = _sanitize(refs_reason, raws, hide)
    if not activity.get("repos"):
        reasons["activity"] = (activity.get("reason")
                                or activity.get("note"))
    reasons = {k: v for k, v in reasons.items() if v}
    activity_elements = any(
        r.get("elements") for r in activity.get("repos") or [])
    has_data = bool(boards or cards or overdue or history or references
                    or epics or activity_elements)
    reason = None
    if not has_data:
        reason = (reasons.get("boards") or reasons.get("history")
                  or reasons.get("references") or reasons.get("activity")
                  or "no coordination data stored yet")
    generated = now or datetime.now(timezone.utc)
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    return {
        "generated_at": generated.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "today": today.isoformat(),
        "timezone": localtime.zone_label(localtime.user_timezone()),
        "filters": {
            "repo": _mask(repo_filter, hide),
            "owner": _mask(owner_filter, hide),
            "board": board_filter,
            "days": days,
            "since": since,
            "until": until,
            "hide_project_names": hide,
            "per_contributor": per_contributor,
        },
        "reason": reason,
        "reasons": reasons,
        "summary": {
            "boards": len(boards),
            "cards": cards_total,
            "overdue": len(overdue),
            "history": len(history),
            "history_total": history_total,
            "references": len(references),
            "references_total": refs_total,
            "epics": len(epics),
        },
        "available_boards": available_boards,
        "boards": boards,
        "overdue": overdue,
        "history": history,
        "references": references,
        "epics": epics,
        "activity": activity,
    }


def coordination_payload(github_db: str, query: str = "", *,
                         section: str | None = None,
                         today: date | None = None,
                         hide: bool | None = None,
                         per_contributor: bool | None = None,
                         now: datetime | None = None,
                         ) -> tuple[int, dict[str, Any]]:
    """``(status, body)`` for ``/api/coordination/*`` (400 on bad params)."""
    filters, error = parse_coordination_query(query)
    if error is not None:
        return 400, error
    payload = build_coordination(
        github_db, filters, today=today, hide=hide,
        per_contributor=per_contributor, now=now)
    if section is None or section == "overview":
        return 200, payload
    sub = {
        "filters": payload["filters"],
        "reason": payload["reason"],
        "reasons": payload["reasons"],
        "summary": payload["summary"],
        "generated_at": payload["generated_at"],
        "today": payload["today"],
        "timezone": payload["timezone"],
        section: payload.get(section),
    }
    if section == "boards":
        sub["available_boards"] = payload["available_boards"]
    return 200, sub
