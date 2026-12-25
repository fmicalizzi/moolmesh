"""Extract references from GitHub issue/PR text (E19 change 2).

Runs over the FULL body before MoolMesh truncates it for ``github_issues``
(``[:500]``) and returns one row per distinct reference: plain ``#n``,
``owner/repo#n``, issue/PR URLs, closing keywords (``closes``, ``fixes``,
``resolves`` and their forms) and configured external codes. Sub-issue and
parent links come from the API, not from text, and are stored by the
harvester with ``ref_type`` ``sub_issue`` / ``parent``.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable

from hub.log import get as get_logger

_log = get_logger("References")

# Stable ref_type values documented in docs/COORDINATION.md.
ISSUE = "issue"
CROSS_REPO = "cross_repo"
URL = "url"
CLOSING = "closing"
EXTERNAL = "external"
SUB_ISSUE = "sub_issue"
PARENT = "parent"

_CLOSING_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b\s*:?\s*"
    r"(?:(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+))?"
    r"#(?P<num>\d+)",
    re.IGNORECASE,
)
_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9_.-]+)/"
    r"(?P<repo>[A-Za-z0-9_.-]+)/(?:issues|pull)/(?P<num>\d+)",
    re.IGNORECASE,
)
_CROSS_RE = re.compile(
    r"(?<![\w/.-])(?P<owner>[A-Za-z0-9_.-]+)/"
    r"(?P<repo>[A-Za-z0-9_.-]+)#(?P<num>\d+)\b"
)
_ISSUE_RE = re.compile(r"(?<![\w/#])#(?P<num>\d+)\b")


@lru_cache(maxsize=128)
def _compiled(pattern: str) -> re.Pattern[str] | None:
    try:
        return re.compile(pattern)
    except re.error as exc:
        _log.warning("reference_patterns: patrón inválido %r: %s", pattern, exc)
        return None


def _overlaps(span: tuple[int, int], taken: list[tuple[int, int]]) -> bool:
    start, end = span
    return any(start < done and seen < end for seen, done in taken)


def extract_references(text: str, *, owner: str = "", repo: str = "",
                       patterns: Iterable[str] = ()) -> list[dict]:
    """Extract distinct references from one piece of text.

    ``owner``/``repo`` qualify relative references (``#12``) with the repo the
    text belongs to. Returns a deterministic list of
    ``{"ref_type", "target_repo", "target_number", "target_code"}``.
    """
    if not text:
        return []
    own = f"{owner}/{repo}" if owner and repo else ""
    found: list[dict] = []
    seen: set[tuple[str, str, int, str]] = set()
    taken: list[tuple[int, int]] = []

    def add(ref_type: str, target_repo: str, target_number: int,
            target_code: str = "") -> None:
        key = (ref_type, target_repo, target_number, target_code)
        if key in seen:
            return
        seen.add(key)
        found.append({
            "ref_type": ref_type,
            "target_repo": target_repo,
            "target_number": target_number,
            "target_code": target_code,
        })

    for m in _CLOSING_RE.finditer(text):
        taken.append(m.span())
        target_repo = own
        if m.group("owner") and m.group("repo"):
            target_repo = f"{m.group('owner')}/{m.group('repo')}"
        add(CLOSING, target_repo, int(m.group("num")))

    for m in _URL_RE.finditer(text):
        if _overlaps(m.span(), taken):
            continue
        taken.append(m.span())
        add(URL, f"{m.group('owner')}/{m.group('repo')}", int(m.group("num")))

    for m in _CROSS_RE.finditer(text):
        if _overlaps(m.span(), taken):
            continue
        taken.append(m.span())
        add(CROSS_REPO, f"{m.group('owner')}/{m.group('repo')}",
            int(m.group("num")))

    for m in _ISSUE_RE.finditer(text):
        if _overlaps(m.span(), taken):
            continue
        taken.append(m.span())
        add(ISSUE, own, int(m.group("num")))

    for raw in patterns or ():
        pat = str(raw)
        if not pat.strip():
            continue
        rx = _compiled(pat)
        if rx is None:
            continue
        for m in rx.finditer(text):
            if not m.group(0):
                continue
            if _overlaps(m.span(), taken):
                continue
            add(EXTERNAL, "", 0, m.group(0))

    found.sort(key=lambda r: (r["ref_type"], r["target_repo"],
                              r["target_number"], r["target_code"]))
    return found
