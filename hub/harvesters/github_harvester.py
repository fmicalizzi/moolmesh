"""GitHub API harvester — polling adaptativo para Issues, PRs, Milestones, Projects."""
from __future__ import annotations

import collections
import hashlib
import json
import re
from datetime import datetime
import sqlite3
import threading
import time

from hub.cache.git_store import GitStore, _to_local_naive
from hub.config import exclusions_of
from hub.integrations.github_client import GitHubClient
from hub.integrations.references import extract_references
from hub.log import get as get_logger

_log = get_logger("GitHubHarvester")


class GitHubHarvester:
    """Polls GitHub API para repos registrados.

    Tres threads con intervalos diferentes (los de REST son configurables):
    - Issues/PRs: cada 60s por defecto ([github] issues_interval_seconds;
      antes 15s fijos) — 304 no gasta cuota
    - Milestones: cada 60s ([github] milestones_interval_seconds)
    - Projects v2: cada 60s ([github] project_interval_seconds)
    """

    ISSUE_PR_INTERVAL: float = 60.0
    MILESTONE_INTERVAL: float = 60.0
    PROJECT_INTERVAL: float = 60.0
    # Throttle for the durable "last GitHub sync" write (#76): the freshness
    # threshold is in minutes, so one write per repo per minute is plenty.
    SYNC_RECORD_INTERVAL: float = 60.0
    # Per-PR stats (#80): at most this many PRs per issues poll (2 GraphQL
    # calls of 25). A larger burst (a newly added repo) is left to
    # ``mool repo backfill-pr-stats``.
    MAX_PR_STATS_PER_POLL: int = 50
    # Repo identity check (#94): GET /repos/{owner}/{repo} per repo at most
    # this often (an ETag makes an unchanged repo a free 304). A repo with no
    # stored GitHub id yet is checked on the next milestones tick.
    IDENTITY_INTERVAL: float = 6 * 3600.0
    IDENTITY_RETRY: float = 600.0  # a repo still without id (failed call)
    # E19 change 2: sub-issue/parent hierarchy and timeline history are
    # fetched for new/updated items, at most this many per issues poll.
    MAX_HIERARCHY_PER_POLL: int = 50
    MAX_ISSUE_EVENTS_PER_POLL: int = 20
    ISSUE_COMMENTS_PER_PAGE: int = 100
    OWNER_PROJECTS_TTL: float = 600.0
    OWNER_PROJECTS_ERROR_TTL: float = 60.0
    # Repo-linked projects are discovered with one GraphQL call per repo;
    # caching them cuts the per-minute quota cost on installs with many repos
    # while board cards are still polled every cycle. A failed list is
    # retried on the next cycle.
    REPO_PROJECTS_TTL: float = 600.0
    REPO_PROJECTS_ERROR_TTL: float = 60.0

    def __init__(self, git_store: GitStore, github_client: GitHubClient,
                 sse_buffer: collections.deque | None = None):
        self._store = git_store
        self._client = github_client
        self._sse_buffer = sse_buffer
        self._running = False
        # Set by stop(): the poll loops wait on it instead of sleeping, so a
        # stop never waits out a 15-60 s interval (#96).
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        # ETags por repo para conditional requests
        self._etags: dict[str, str] = {}  # "owner/repo/issues" -> etag
        self._sync_recorded: dict[int, float] = {}  # repo_id -> monotonic
        self._identity_checked: dict[int, float] = {}  # repo_id -> monotonic
        self._identity_etags: dict[int, str] = {}  # repo_id -> etag
        # Backoff de log por repo+poll: fallos consecutivos y tipo del último error
        self._error_counts: dict[str, int] = {}
        self._error_types: dict[str, str] = {}
        # Cache config para evitar re-read en cada tick
        self._config_cache: dict | None = None
        self._config_cache_time: float = 0
        self._config_cache_ttl: float = 60.0  # 60 segundos
        # Excluded repos already logged as skipped (#95), logged once each.
        self._excluded_logged: set[str] = set()
        # E20 change 6: ETag and default branch per clone-less repo.
        self._remote_commit_etags: dict[int, str] = {}
        self._remote_branches: dict[int, str] = {}
        # Owner-level Projects v2 discovery, cached per poll cycle.
        self._owner_projects_cache: dict[str, tuple[float, list | None]] = {}
        # Repo-linked Projects v2 discovery, cached per repo (TTL above).
        self._repo_projects_cache: dict[str, tuple[float, list | None]] = {}
        self._rate_limit_wait_logged_until: float = 0.0
        # One Projects poll cycle across every repo: plans deduplicated by
        # project_id and the batched updatedAt check.
        self._project_cycle: dict | None = None

    def start(self) -> None:
        self._running = True
        self._stop_event.clear()
        # Thread 1: Issues/PRs (intervalo configurable, 60 s por defecto)
        t1 = threading.Thread(target=self._loop_issues_prs, daemon=True)
        # Thread 2: Milestones (60s)
        t2 = threading.Thread(target=self._loop_milestones, daemon=True)
        # Thread 3: Projects v2 (60s)
        t3 = threading.Thread(target=self._loop_projects, daemon=True)
        self._threads = [t1, t2, t3]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        for t in self._threads:
            t.join(timeout=5)

    def _loop_issues_prs(self) -> None:
        while self._running:
            try:
                self._poll_all_repos(self._poll_issues_prs)
            except Exception:
                _log.warning("Error polling issues/PRs", exc_info=True)
            self._stop_event.wait(self._issues_interval_seconds())

    def _loop_milestones(self) -> None:
        while self._running:
            try:
                self._poll_identities()
            except Exception:
                _log.warning("Error checking repo identities", exc_info=True)
            try:
                self._poll_remote_commits()
            except Exception:
                _log.warning("Error polling remote commits", exc_info=True)
            try:
                self._poll_all_repos(self._poll_milestones)
            except Exception:
                _log.warning("Error polling milestones", exc_info=True)
            self._stop_event.wait(self._milestones_interval_seconds())

    def _loop_projects(self) -> None:
        while self._running:
            wait = self._graphql_blocked_seconds(None)
            if wait > 0:
                now = time.time()
                if self._rate_limit_wait_logged_until <= now:
                    _log.warning(
                        "Projects: GraphQL quota agotada; los tableros se "
                        "conservan y se reintentan en %.0f s", wait)
                    self._rate_limit_wait_logged_until = now + wait
                self._stop_event.wait(min(wait, 3600.0))
                continue
            try:
                self._poll_all_repos(self._poll_projects)
            except Exception:
                _log.warning("Error polling projects", exc_info=True)
            self._stop_event.wait(self._project_interval_seconds())

    def _get_cached_config(self):
        """Retorna config cacheada, recargando si expiró."""
        from hub.config import load_config
        now = time.time()
        if self._config_cache is None or (now - self._config_cache_time) > self._config_cache_ttl:
            self._config_cache = load_config()
            self._config_cache_time = now
        return self._config_cache

    def _issues_interval_seconds(self) -> float:
        """Configured issues/PRs poll cadence ([github] issues_interval_seconds)."""
        return self._configured_interval("github_issues_interval_seconds",
                                         self.ISSUE_PR_INTERVAL)

    def _milestones_interval_seconds(self) -> float:
        """Configured milestones poll cadence ([github] milestones_interval_seconds)."""
        return self._configured_interval("github_milestones_interval_seconds",
                                         self.MILESTONE_INTERVAL)

    def _configured_interval(self, attr: str, fallback: float) -> float:
        try:
            config = self._get_cached_config()
        except Exception:
            return fallback
        value = getattr(config, attr, None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return fallback
        return float(value) if value > 0 else fallback

    def _poll_all_repos(self, poll_fn) -> None:
        """Itera repos registrados que tengan github_enabled.

        A Projects poll runs as one cycle across every repo: discovery is
        queued per repo and cards are read once per project after all linked
        repos are known (see ``_poll_projects``).
        """
        if getattr(poll_fn, "__func__", None) is GitHubHarvester._poll_projects:
            if self._project_cycle is None:
                self._project_cycle = {"plans": {}, "repo_projects": {},
                                       "repo_list_ok": {}, "repo_names": {}}
                try:
                    self._poll_all_repos_inner(poll_fn)
                    self._process_project_cycle(self._project_cycle)
                finally:
                    self._project_cycle = None
                return
        self._poll_all_repos_inner(poll_fn)

    def _poll_all_repos_inner(self, poll_fn) -> None:
        """Itera repos registrados que tengan github_enabled."""
        config = self._get_cached_config()
        excl = exclusions_of(config)
        for repo_config in config.repos:
            if not self._running or not repo_config.github_enabled:
                continue
            if self._excluded(excl, repo_config):
                continue  # confidential (#95): no API call
            repo_id = self._store.get_repo_id(repo_config.path)
            if repo_id is None:
                continue
            repo_name = f"{repo_config.owner}/{repo_config.repo}"
            error_key = f"{poll_fn.__name__}:{repo_name}"
            try:
                poll_fn(repo_id, repo_config.owner, repo_config.repo)
            except Exception as e:
                self._log_repo_error(error_key, repo_name, e)
            else:
                self._error_counts.pop(error_key, None)
                self._error_types.pop(error_key, None)

    def _project_interval_seconds(self) -> float:
        """Configured Projects poll cadence ([github] project_interval_seconds)."""
        return self._configured_interval("github_project_interval_seconds",
                                         self.PROJECT_INTERVAL)

    def _issues_interval_seconds(self) -> float:
        """Configured issues/PRs poll cadence ([github] issues_interval_seconds)."""
        return self._configured_interval("github_issues_interval_seconds",
                                         self.ISSUE_PR_INTERVAL)

    def _milestones_interval_seconds(self) -> float:
        """Configured milestones poll cadence ([github] milestones_interval_seconds)."""
        return self._configured_interval("github_milestones_interval_seconds",
                                         self.MILESTONE_INTERVAL)

    def _configured_interval(self, attr: str, fallback: float) -> float:
        try:
            config = self._get_cached_config()
        except Exception:
            return fallback
        value = getattr(config, attr, None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return fallback
        return float(value) if value > 0 else fallback

    def _project_full_refresh_seconds(self) -> float:
        """Safety full card refresh interval; 0 disables it."""
        try:
            config = self._get_cached_config()
        except Exception:
            return 30.0 * 60.0
        value = getattr(config, "github_project_full_refresh_minutes", 30)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            value = 30
        return max(0.0, float(value)) * 60.0

    def _poll_identities(self) -> None:
        """Keep each repo's numeric GitHub id and current name (#94).

        At most one ``GET /repos/{owner}/{repo}`` per repo per
        ``IDENTITY_INTERVAL`` (immediately for a repo with no id yet). A
        transfer or rename updates the existing row and config entry, so the
        series keeps its ``repo_id``.
        """
        config = self._get_cached_config()
        now = time.monotonic()
        renamed = False
        excl = exclusions_of(config)
        for repo_config in config.repos:
            if not self._running or not repo_config.github_enabled:
                continue
            if self._excluded(excl, repo_config):
                continue  # confidential (#95): no API call
            repo_id = self._store.get_repo_id(repo_config.path)
            if repo_id is None:
                continue
            last = self._identity_checked.get(repo_id)
            interval = (self.IDENTITY_INTERVAL
                        if self._store.get_github_id(repo_id) is not None
                        else self.IDENTITY_RETRY)
            if last is not None and now - last < interval:
                continue
            self._identity_checked[repo_id] = now
            try:
                status, etag, new_path = sync_repo_identity(
                    self._store, self._client, repo_id, repo_config,
                    etag=self._identity_etags.get(repo_id))
            except Exception as e:
                self._log_repo_error(
                    f"identity:{repo_config.owner}/{repo_config.repo}",
                    f"{repo_config.owner}/{repo_config.repo}", e)
                continue
            if etag:
                self._identity_etags[repo_id] = etag
            if new_path is not None:
                renamed = True
        if renamed:
            self._config_cache = None  # the next tick reads the new names

    def _excluded(self, excl, repo_config) -> bool:
        """True (and logged once) for a registered repo now excluded (#95)."""
        if not excl.matches(repo_config.owner, repo_config.repo):
            return False
        name = f"{repo_config.owner}/{repo_config.repo}"
        if name not in self._excluded_logged:
            self._excluded_logged.add(name)
            _log.info("Repo excluido (exclude_owners/exclude_repos), sin "
                      "llamadas a GitHub: %s", name)
        return True

    def _log_repo_error(self, error_key: str, repo_name: str, exc: Exception) -> None:
        """Log con backoff: traceback completo solo en el primer fallo o si
        cambia el tipo de error; los fallos consecutivos repetidos van en
        una línea para no spamear el log cada ciclo de polling."""
        err_type = type(exc).__name__
        if self._error_types.get(error_key) == err_type:
            count = self._error_counts.get(error_key, 0) + 1
        else:
            count = 1
        self._error_counts[error_key] = count
        self._error_types[error_key] = err_type

        if count == 1:
            _log.warning("Error en %s (%s)", repo_name, err_type, exc_info=True)
        else:
            _log.warning("Error en %s (%s, fallo consecutivo #%d): %s",
                         repo_name, err_type, count, exc)

    def _poll_issues_prs(self, repo_id: int, owner: str, repo: str) -> None:
        """Fetch issues+PRs via REST, detect cambios, upsert en SQLite."""
        etag_key = f"{owner}/{repo}/issues"
        etag = self._etags.get(etag_key)

        status, data, new_etag = self._client.list_issues(
            owner, repo, state="all", etag=etag
        )

        if new_etag:
            self._etags[etag_key] = new_etag
        if status in (200, 304):
            # 304 = GitHub confirmed the cache is current: also a successful
            # sync. Recorded for the stale-data flag (#76).
            self._record_sync(repo_id)
        if status == 304:
            if self._references_enabled():
                try:
                    self._sync_issue_hierarchy(repo_id, owner, repo)
                except Exception:
                    _log.warning("Issue hierarchy %s/%s: error inesperado",
                                 owner, repo, exc_info=True)
            if self._status_history_enabled():
                try:
                    # A card can move in Projects without changing the issue's
                    # updated_at; read the exact history of those elements even
                    # when the issues list is unchanged.
                    self._sync_issue_events(repo_id, owner, repo, [], {})
                except Exception:
                    _log.warning("Issue events %s/%s: error inesperado", owner,
                                 repo, exc_info=True)
            return  # Sin cambios
        if data is None:
            return

        # Cached PR updated_at before the upsert: what is new/updated (#80)
        prev_prs = self._store.get_pr_updated_map(repo_id)
        raw_prev_issues = self._store.get_issue_updated_map(repo_id)
        prev_issues = raw_prev_issues if isinstance(raw_prev_issues, dict) else {}

        # Separar issues y PRs, enriquecer PRs con review info
        issues = shape_issues(data)

        self._store.upsert_issues(repo_id, issues)
        try:
            self._sync_pr_stats(repo_id, owner, repo, data, prev_prs)
        except Exception:
            # Best effort (#80): the issues/PRs are stored; stats can wait.
            _log.warning("PR stats %s/%s: error inesperado", owner, repo,
                         exc_info=True)

        # E19 change 2: references from the FULL title/body before truncation.
        # Gated by [github] references (default false): off, nothing extra is
        # requested or stored.
        if self._references_enabled():
            patterns = self._reference_patterns()
            try:
                store_issue_references(self._store, repo_id, owner, repo, data,
                                       patterns)
            except Exception:
                _log.warning("References %s/%s: error inesperado", owner, repo,
                             exc_info=True)
            try:
                self._sync_issue_hierarchy(repo_id, owner, repo)
            except Exception:
                _log.warning("Issue hierarchy %s/%s: error inesperado", owner,
                             repo, exc_info=True)
            try:
                self._sync_comments(repo_id, owner, repo, patterns)
            except Exception:
                _log.warning("Comments %s/%s: error inesperado", owner, repo,
                             exc_info=True)
        # E19 change 3: timeline events (closed/reopened/project status),
        # gated by [github] status_history (default false).
        if self._status_history_enabled():
            try:
                self._sync_issue_events(repo_id, owner, repo, data, prev_issues)
            except Exception:
                _log.warning("Issue events %s/%s: error inesperado", owner, repo,
                             exc_info=True)

        # Push cambios significativos a SSE
        if self._sse_buffer is not None and issues:
            self._sse_buffer.append({
                "type": "github_update",
                "subtype": "issues_prs",
                "repo": f"{owner}/{repo}",
                "count": len(issues),
            })

    def _reference_patterns(self) -> list[str]:
        try:
            cfg = self._get_cached_config()
        except Exception:
            return []
        raw = getattr(cfg, "reference_patterns", None) or []
        return [str(p) for p in raw if str(p).strip()]

    def _config_flag(self, attr: str) -> bool:
        """Read a boolean [github] option (missing/unreadable config = off)."""
        try:
            cfg = self._get_cached_config()
        except Exception:
            return False
        return bool(getattr(cfg, attr, False))

    def _board_fields_enabled(self) -> bool:
        """Full Projects v2 boards ([github] board_fields, default false)."""
        return self._config_flag("github_board_fields")

    def _references_enabled(self) -> bool:
        """References, comments and hierarchy ([github] references, default false)."""
        return self._config_flag("github_references")

    def _status_history_enabled(self) -> bool:
        """Timeline/GraphQL status history and diffs ([github] status_history, default false)."""
        return self._config_flag("github_status_history")

    def _sync_issue_hierarchy(self, repo_id: int, owner: str,
                              repo: str) -> None:
        """Fetch parent/sub-issue links for pending cached issues.

        Pending means no hierarchy marker for the issue's current
        ``updated_at``: a burst larger than ``MAX_HIERARCHY_PER_POLL`` drains
        over the next polls (including 304 polls), and cached issues from
        before the marker existed are filled without waiting for an edit.
        Only with ``[github] references = true`` (default off).
        """
        if not self._references_enabled():
            return
        try:
            pending = list(self._store.list_issues_missing_hierarchy(repo_id))
        except (AttributeError, TypeError):
            return  # stand-in store without the marker table
        if not pending:
            return
        skipped = len(pending) - self.MAX_HIERARCHY_PER_POLL
        batch = pending[: self.MAX_HIERARCHY_PER_POLL]
        if skipped > 0:
            _log.info("%s/%s: %d issues sin jerarquía en este ciclo (tope %d)",
                      owner, repo, skipped, self.MAX_HIERARCHY_PER_POLL)
        updated_ats = {int(n): upd for n, upd in batch}
        fetch_issue_hierarchy(self._store, self._client, repo_id, owner, repo,
                              [int(n) for n, _upd in batch],
                              synced_updated_at=updated_ats)

    def _sync_comments(self, repo_id: int, owner: str, repo: str,
                       patterns: list[str]) -> None:
        """Poll issue/PR comments (ETag) and extract their references.

        Only with ``[github] references = true`` (default off).
        """
        if not self._references_enabled():
            return
        etag_key = f"{owner}/{repo}/comments"
        etag = self._etags.get(etag_key)
        result = self._client.list_issue_comments(owner, repo, etag=etag)
        if not (isinstance(result, tuple) and len(result) == 3):
            return  # stand-in client without the method: skip
        status, data, new_etag = result
        if new_etag:
            self._etags[etag_key] = new_etag
        if status != 200 or not isinstance(data, list):
            return
        store_comment_references(self._store, repo_id, owner, repo, data,
                                 patterns)

    def _sync_issue_events(self, repo_id: int, owner: str, repo: str,
                           items: list[dict],
                           prev_issues: dict[int, str]) -> None:
        """Read the timeline of new/updated items and of moved cards.

        Elements with Projects movement captured as a poll diff whose exact
        history is still pending come first, so a column change is covered in
        the report window even when the issue's ``updated_at`` did not change.
        Only with ``[github] status_history = true`` (default off).
        """
        if not self._status_history_enabled():
            return
        todo: list[int] = []
        seen: set[int] = set()
        getter = getattr(self._store,
                         "list_project_moved_missing_events", None)
        # While the GraphQL quota is exhausted the exact status history
        # cannot be read; keep the moved elements pending for after the reset
        # instead of retrying them every poll.
        if callable(getter) and self._graphql_blocked_seconds(owner) <= 0:
            try:
                moved = getter(repo_id)
            except Exception:
                moved = []
            for number in moved or []:
                try:
                    n = int(number)
                except (TypeError, ValueError):
                    continue
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        for item in items:
            n = item.get("number")
            if n is None:
                continue
            upd = _to_local_naive(item.get("updated_at") or "")
            if prev_issues.get(n) == upd:
                continue
            number = int(n)
            if number in seen:
                continue
            seen.add(number)
            todo.append(number)
        if not todo:
            return
        skipped = len(todo) - self.MAX_ISSUE_EVENTS_PER_POLL
        todo = todo[: self.MAX_ISSUE_EVENTS_PER_POLL]
        if skipped > 0:
            _log.info("%s/%s: %d elementos sin timeline en este ciclo (tope %d);"
                      " completalos con: mool repo backfill-issue-events",
                      owner, repo, skipped, self.MAX_ISSUE_EVENTS_PER_POLL)
        fetch_issue_events(self._store, self._client, repo_id, owner, repo,
                           todo, max_pages=10)

    def _sync_pr_stats(self, repo_id: int, owner: str, repo: str,
                       items: list[dict], prev_prs: dict[int, str]) -> None:
        """Fetch +/-, files and closing refs of the new/updated PRs (#80).

        Only PRs that are new to the cache or whose ``updated_at`` changed,
        and whose stored stats do not already describe that ``updated_at``
        (a re-sync is a no-op). Capped at ``MAX_PR_STATS_PER_POLL``. Best
        effort: a failed call is logged and the PRs stay without stats —
        the issues sync already completed.
        """
        have = self._store.get_pr_stats_updated_map(repo_id)
        todo: list[int] = []
        for item in items:
            if "pull_request" not in item:
                continue
            n = item["number"]
            upd = item.get("updated_at")
            if prev_prs.get(n) == _to_local_naive(upd or ""):
                continue  # Unchanged since the last poll
            if n in have and have[n] == upd:
                continue  # Stats already match this version of the PR
            todo.append(n)
        if not todo:
            return
        skipped = len(todo) - self.MAX_PR_STATS_PER_POLL
        todo = todo[: self.MAX_PR_STATS_PER_POLL]
        if skipped > 0:
            _log.info("%s/%s: %d PRs sin stats en este ciclo (tope %d); "
                      "completalas con: mool repo backfill-pr-stats",
                      owner, repo, skipped, self.MAX_PR_STATS_PER_POLL)
        fetch_pr_stats(self._store, self._client, repo_id, owner, repo, todo)

    def _record_sync(self, repo_id: int) -> None:
        """Persist the sync time, at most once per ``SYNC_RECORD_INTERVAL``."""
        now = time.monotonic()
        last = self._sync_recorded.get(repo_id)
        if last is not None and now - last < self.SYNC_RECORD_INTERVAL:
            return
        self._store.mark_github_sync(repo_id)
        self._sync_recorded[repo_id] = now

    def _poll_remote_commits(self) -> None:
        """Fetch default-branch commits for clone-less repos (E20 change 6).

        Off unless ``[github] remote_commits = true`` (default false). Only
        ``kind == "remote"`` repos (no local clone) are read: cloned repos
        keep coming from git, so their commits are never duplicated. Stored
        in the existing ``git_commits`` table (``INSERT OR IGNORE`` on
        ``(repo_id, sha)``), in the same poll cadence as milestones.
        """
        try:
            config = self._get_cached_config()
        except Exception:
            return
        if not getattr(config, "github_remote_commits", False):
            return
        excl = exclusions_of(config)
        for repo_config in getattr(config, "repos", []) or []:
            if not getattr(repo_config, "github_enabled", True):
                continue
            if getattr(repo_config, "kind", "code") != "remote":
                continue  # cloned repos come from git: never duplicate
            if self._excluded(excl, repo_config):
                continue
            repo_id = self._store.get_repo_id(repo_config.path)
            if repo_id is None:
                continue
            name = f"{repo_config.owner}/{repo_config.repo}"
            try:
                self._sync_remote_commits(
                    repo_id, repo_config.owner, repo_config.repo)
            except Exception as e:
                self._log_repo_error(f"remote_commits:{name}", name, e)

    def _sync_remote_commits(self, repo_id: int, owner: str,
                             repo: str) -> int:
        branch = self._remote_branches.get(repo_id)
        if branch is None:
            branch = ""
            try:
                info = self._client.get_repo(owner, repo)
                if (isinstance(info, tuple) and len(info) == 3
                        and info[0] == 200 and isinstance(info[1], dict)):
                    branch = str(info[1].get("default_branch") or "")
                    self._remote_branches[repo_id] = branch
            except Exception:
                branch = ""
        stored, etag, status = fetch_remote_commits(
            self._store, self._client, repo_id, owner, repo,
            etag=self._remote_commit_etags.get(repo_id), branch=branch)
        if etag:
            self._remote_commit_etags[repo_id] = etag
        if stored:
            _log.info("%s/%s: %d commits from the default branch (API)",
                      owner, repo, stored)
        return stored

    def _poll_milestones(self, repo_id: int, owner: str, repo: str) -> None:
        """Fetch milestones via REST (ETag conditional: an unchanged repo is
        a free 304, so the 60 s cadence does not spend REST quota)."""
        etag_key = f"{owner}/{repo}/milestones"
        etag = self._etags.get(etag_key)
        status, data, new_etag = self._client.list_milestones(
            owner, repo, etag=etag)
        if new_etag:
            self._etags[etag_key] = new_etag
        if status == 304:
            return
        if status != 200 or data is None:
            return

        milestones = []
        for m in data:
            milestones.append({
                "number": m["number"],
                "title": m["title"],
                "state": m["state"],
                "due_on": m.get("due_on"),
                "open_issues": m.get("open_issues", 0),
                "closed_issues": m.get("closed_issues", 0),
                "updated_at": m.get("updated_at", ""),
            })

        self._store.upsert_milestones(repo_id, milestones)

    def _get_owner_projects(self, owner: str) -> list[dict] | None:
        """Projects v2 owned by ``owner`` (org or user), cached per poll."""
        getter = getattr(self._client, "get_owner_projects_v2", None)
        if not callable(getter):
            return None
        key = owner.lower()
        now = time.monotonic()
        cached = self._owner_projects_cache.get(key)
        if cached is not None:
            ttl = (self.OWNER_PROJECTS_TTL if cached[1] is not None
                   else self.OWNER_PROJECTS_ERROR_TTL)
            if now - cached[0] < ttl:
                return cached[1]
        try:
            projects = getter(owner)
        except Exception:
            _log.warning("Projects dueño %s: error inesperado", owner,
                         exc_info=True)
            projects = None
        self._owner_projects_cache[key] = (now, projects)
        return projects

    def _get_repo_projects(self, repo_id: int, owner: str,
                           repo: str) -> list[dict] | None:
        """Projects v2 linked to a repo, cached per repo with a TTL."""
        getter = getattr(self._client, "get_repo_projects_v2", None)
        if not callable(getter):
            return None
        key = f"{repo_id}:{owner}/{repo}".lower()
        now = time.monotonic()
        cached = self._repo_projects_cache.get(key)
        if cached is not None:
            ttl = (self.REPO_PROJECTS_TTL if cached[1] is not None
                   else self.REPO_PROJECTS_ERROR_TTL)
            if now - cached[0] < ttl:
                return cached[1]
        try:
            projects = getter(owner, repo)
        except Exception:
            _log.warning("Projects %s/%s: error inesperado", owner, repo,
                         exc_info=True)
            projects = None
        if not isinstance(projects, list):
            projects = None
        self._repo_projects_cache[key] = (now, projects)
        return projects

    def _graphql_blocked_seconds(self, owner: str | None) -> float:
        fn = getattr(self._client, "graphql_blocked_seconds", None)
        if not callable(fn):
            return 0.0
        try:
            value = fn(owner)
        except Exception:
            return 0.0
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        return max(0.0, float(value))

    def _graphql_last_error(self, owner: str | None) -> str:
        fn = getattr(self._client, "graphql_last_error", None)
        if not callable(fn):
            return ""
        try:
            value = fn(owner)
        except Exception:
            return ""
        return value if isinstance(value, str) else ""

    def _record_project_failure(self, repo_id: int, project_id: str,
                                reason: str) -> None:
        fn = getattr(self._store, "record_project_read_failure", None)
        if not callable(fn):
            return
        try:
            fn(repo_id, project_id, reason)
        except Exception:
            _log.warning("Projects: no se pudo registrar el fallo de %s",
                         project_id, exc_info=True)

    def _record_project_success(self, repo_id: int, project_id: str,
                                updated_at: str | None = None) -> None:
        fn = getattr(self._store, "record_project_read_success", None)
        if not callable(fn):
            return
        try:
            if updated_at:
                try:
                    fn(repo_id, project_id, updated_at)
                except TypeError:
                    fn(repo_id, project_id)
            else:
                fn(repo_id, project_id)
        except Exception:
            _log.warning("Projects: no se pudo limpiar el fallo de %s",
                         project_id, exc_info=True)

    def _mark_stored_projects_failed(self, repo_id: int, reason: str) -> None:
        """Mark the stored boards whose home is this repo as failed.

        A project linked to several repos is stored under each; only its home
        repo (lowest linked repo_id) records the skipped-cycle failure so one
        exhaustion event counts once per board instead of once per copy.
        """
        lister = getattr(self._store, "list_projects", None)
        if not callable(lister):
            return
        try:
            projects = lister(repo_id)
        except Exception:
            return
        home_getter = getattr(self._store, "get_project_home", None)
        seen: set[str] = set()
        for project in projects or []:
            pid = str((project or {}).get("project_id") or "")
            if not pid or pid in seen:
                continue
            if callable(home_getter):
                try:
                    home = home_getter(pid)
                except Exception:
                    home = None
                if home is not None and int(home) != repo_id:
                    continue
            seen.add(pid)
            self._record_project_failure(repo_id, pid, reason)

    def _poll_projects(self, repo_id: int, owner: str, repo: str) -> None:
        """Discover Projects v2 for a repo and plan the cycle's board reads.

        Inside ``_poll_all_repos`` every repo is discovered first and cards are
        read once per ``project_id`` (then stored under each linked repo).
        A direct call is a one-repo cycle of its own.
        """
        cycle = self._project_cycle
        standalone = cycle is None
        if standalone:
            cycle = {"plans": {}, "repo_projects": {},
                     "repo_list_ok": {}, "repo_names": {}}
            self._project_cycle = cycle
        try:
            self._discover_repo_projects(repo_id, owner, repo, cycle)
            if standalone:
                self._process_project_cycle(cycle)
        finally:
            if standalone:
                self._project_cycle = None

    def _discover_repo_projects(self, repo_id: int, owner: str, repo: str,
                                cycle: dict) -> None:
        if self._graphql_blocked_seconds(owner) > 0:
            # Quota already exhausted for this token: do not burn requests;
            # the stored boards were not refreshed this cycle.
            self._mark_stored_projects_failed(repo_id, "GraphQL rate limit")
            cycle["repo_list_ok"][repo_id] = False
            return
        board_fields = self._board_fields_enabled()
        repo_projects = self._get_repo_projects(repo_id, owner, repo)
        repo_list_ok = isinstance(repo_projects, list)
        projects: list[dict] = list(repo_projects) if repo_list_ok else []
        linked_ids = {str(p.get("id")) for p in projects
                      if isinstance(p, dict) and p.get("id")}
        # Owner-level discovery is opt-in with [github] board_fields (default
        # off): the default lite read only sees boards linked to the repo.
        if board_fields:
            owner_projects = self._get_owner_projects(owner)
            owner_list_ok = isinstance(owner_projects, list)
        else:
            owner_projects = []
            owner_list_ok = True
        extra: list[dict] = []
        if board_fields and owner_list_ok:
            for project in owner_projects:
                if not isinstance(project, dict):
                    continue
                pid = str(project.get("id") or "")
                if not pid or pid in linked_ids:
                    continue
                home = self._store.get_project_home(pid)
                if home is not None and home != repo_id:
                    continue  # another linked repo is the project's home
                extra.append(project)
        combined = projects + extra
        if not repo_list_ok or not owner_list_ok:
            # Without a complete list (repo-linked or owner-level) we cannot
            # discover every board of this repo; mark the stored ones that
            # were not read as failed instead of losing the failure silently.
            combined_ids = {str(p.get("id")) for p in combined
                            if isinstance(p, dict) and p.get("id")}
            reason = self._graphql_last_error(owner) or (
                "project list read failed")
            lister = getattr(self._store, "list_projects", None)
            try:
                stored = lister(repo_id) if callable(lister) else []
            except Exception:
                stored = []
            for project in stored or []:
                pid = str((project or {}).get("project_id") or "")
                if pid and pid not in combined_ids:
                    self._record_project_failure(repo_id, pid, reason)
        if not combined:
            cycle["repo_list_ok"][repo_id] = repo_list_ok
            cycle["repo_projects"][repo_id] = set()
            if repo_list_ok and board_fields:
                removed = self._store.prune_unassigned_project_items(repo_id)
                if removed:
                    _log.info("Projects %s/%s: %d tarjetas viejas sin proyecto "
                              "podadas", owner, repo, removed)
            return

        self._store.upsert_projects(repo_id, [
            {**project, "owner": project.get("owner") or owner}
            for project in combined
        ])
        pids: set[str] = set()
        for project in combined:
            pid = str(project.get("id") or "")
            if not pid:
                continue
            pids.add(pid)
            entry = cycle["plans"].get(pid)
            if entry is None:
                entry = {
                    "project": project,
                    "owner": project.get("owner") or owner,
                    "title": project.get("title", ""),
                    "repo_ids": [],
                }
                cycle["plans"][pid] = entry
            elif not entry.get("owner"):
                entry["owner"] = project.get("owner") or owner
            if repo_id not in entry["repo_ids"]:
                entry["repo_ids"].append(repo_id)
        cycle["repo_projects"][repo_id] = pids
        cycle["repo_list_ok"][repo_id] = repo_list_ok
        cycle["repo_names"][repo_id] = f"{owner}/{repo}"

    def _fetch_project_items(self, project_id: str, project_title: str,
                             lite: bool = False) -> list[dict] | None:
        """Read every card page of one board once (None on failed read).

        With ``lite=True`` (default config, ``board_fields = false``) it asks
        for the 1.39.1-shaped read (Status among the first 10 field values,
        no typed fields, no content_repo) and strips any extra keys a stub
        client might return, so nothing beyond the lite model is stored.
        """
        if lite and hasattr(type(self._client), "get_project_items_lite"):
            getter = self._client.get_project_items_lite
        else:
            getter = self._client.get_project_items
        all_items: list[dict] = []
        cursor = None
        seen_cursors: set[str] = set()
        while True:
            items, next_cursor, has_next = getter(project_id, after=cursor)
            if items is None:
                return None
            for item in items:
                item["project_title"] = project_title
                item["project_id"] = project_id
                if lite:
                    item["fields"] = []
                    item.pop("content_repo", None)
            all_items.extend(items)
            if not has_next:
                break
            if not next_cursor or next_cursor in seen_cursors:
                return None
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return all_items

    def _fetch_projects_updated_at(self, plans: dict) -> dict[str, str] | None:
        """One batched ``updatedAt`` check per token (None if unavailable)."""
        getter = getattr(self._client, "get_projects_updated_at", None)
        if not callable(getter):
            return None
        token_of = getattr(self._client, "token_for_owner", None)
        groups: dict[object, tuple[str, list[str]]] = {}
        for pid, plan in plans.items():
            owner = str(plan.get("owner") or "")
            key: object = owner
            if callable(token_of):
                try:
                    key = token_of(owner) if owner else ""
                except Exception:
                    key = owner
            group = groups.get(key)
            if group is None:
                groups[key] = (owner, [pid])
            else:
                group[1].append(pid)
        merged: dict[str, str] = {}
        for _key, (rep_owner, ids) in groups.items():
            try:
                try:
                    res = getter(ids, owner=rep_owner)
                except TypeError:
                    res = getter(ids)
            except Exception:
                _log.warning("Projects: error inesperado al leer updatedAt",
                             exc_info=True)
                res = None
            if isinstance(res, dict):
                for pid, value in res.items():
                    if str(pid) in plans and value:
                        merged[str(pid)] = str(value)
        return merged

    def _ensure_project_copies(self, project_id: str,
                               repo_ids: list[int]) -> None:
        """Give a linked repo its card copy after a skipped board read."""
        has_items = getattr(self._store, "has_project_items", None)
        copier = getattr(self._store, "copy_project_items", None)
        if not callable(has_items) or not callable(copier):
            return
        home = None
        home_getter = getattr(self._store, "get_project_home", None)
        if callable(home_getter):
            try:
                home = home_getter(project_id)
            except Exception:
                home = None
        if home is None and repo_ids:
            home = min(repo_ids)
        if home is None:
            return
        try:
            if not has_items(home, project_id):
                return
            for rid in repo_ids:
                if int(rid) == int(home):
                    continue
                if has_items(rid, project_id):
                    continue
                copier(home, rid, project_id)
        except Exception:
            _log.warning("Projects: no se pudo copiar las tarjetas de %s",
                         project_id, exc_info=True)

    def _process_project_cycle(self, cycle: dict) -> None:
        plans = cycle.get("plans") or {}
        if not plans:
            return
        board_fields = self._board_fields_enabled()
        status_history = self._status_history_enabled()
        # The batched updatedAt check only exists for the full board read
        # (board_fields = true). With the default lite read every board is
        # read once per cycle with the 1.39.1-shaped query — never more
        # requests than 1.39.1 (lists are cached, reads deduped by project).
        updates = (self._fetch_projects_updated_at(plans)
                   if board_fields else None)
        refresh_seconds = self._project_full_refresh_seconds()
        now = time.time()
        success_pids: set[str] = set()
        for pid in sorted(plans):
            plan = plans[pid]
            owner = str(plan.get("owner") or "")
            title = str(plan.get("title") or "")
            links = self._store.get_project_links(pid)
            if not isinstance(links, list):
                links = []
            if not links:
                links = [{"repo_id": rid, "failures": 0,
                          "last_read_ok_at": None, "project_updated_at": ""}
                         for rid in plan.get("repo_ids") or []]
            repo_ids = [int(link["repo_id"]) for link in links]
            if not repo_ids:
                continue
            fetched = None
            if board_fields:
                failures = max((int(link.get("failures") or 0)
                                for link in links), default=0)
                last_ok = [link.get("last_read_ok_at") for link in links]
                new_link = any(not value for value in last_ok)
                stored_updated = next(
                    (str(link.get("project_updated_at") or "")
                     for link in links if link.get("project_updated_at")), "")
                refresh_due = False
                if refresh_seconds > 0:
                    parsed: list[datetime] = []
                    bad = False
                    for value in last_ok:
                        if not value:
                            continue
                        try:
                            parsed.append(datetime.fromisoformat(str(value)))
                        except (TypeError, ValueError):
                            bad = True
                    if bad or not parsed:
                        refresh_due = True
                    else:
                        try:
                            oldest = min(parsed)
                            refresh_due = (
                                now - oldest.timestamp()) >= refresh_seconds
                        except (TypeError, ValueError, OverflowError):
                            refresh_due = True
                read_due = (new_link or failures > 0 or not stored_updated
                            or refresh_due)
                fetched = (None if updates is None else updates.get(pid))
                changed = not fetched or fetched != stored_updated
                if not read_due and not changed:
                    self._ensure_project_copies(pid, repo_ids)
                    success_pids.add(pid)
                    continue
            items = self._fetch_project_items(pid, title,
                                              lite=not board_fields)
            if items is None:
                reason = self._graphql_last_error(owner) or "incomplete read"
                self._record_project_failure(repo_ids[0], pid, reason)
                _log.warning("Projects %s/%s: no se pudieron leer las tarjetas "
                             "de %s (%s); se conserva el tablero",
                             owner, cycle.get("repo_names", {}).get(
                                 repo_ids[0], ""), pid, reason)
                continue
            for rid in repo_ids:
                self._store.upsert_project_items(
                    rid, items, prune=board_fields, project_ids=[pid],
                    record_diffs=status_history and board_fields)
            self._record_project_success(repo_ids[0], pid,
                                         updated_at=fetched)
            success_pids.add(pid)

        if not board_fields:
            return
        for repo_id, pids in (cycle.get("repo_projects") or {}).items():
            if not cycle.get("repo_list_ok", {}).get(repo_id):
                continue
            if not pids or not pids.issubset(success_pids):
                continue
            removed = self._store.prune_unassigned_project_items(repo_id)
            if removed:
                _log.info("Projects %s: %d tarjetas viejas sin proyecto "
                          "podadas", cycle.get("repo_names", {}).get(
                              repo_id, str(repo_id)), removed)

    @staticmethod
    def _determine_pr_state(issue_data: dict) -> str:
        """Mapea un issue (que es PR) a estado del pipeline.

        Estados: draft, review, approved, merged, closed
        """
        pr_data = issue_data.get("pull_request", {})

        if pr_data.get("merged_at"):
            return "merged"
        if issue_data.get("state") == "closed":
            return "closed"
        if issue_data.get("draft"):
            return "draft"

        # Sin info de reviews en /issues endpoint, default a "review"
        return "review"


BODY_MAX_CHARS = 500
_ISSUE_NUMBER_IN_URL = re.compile(r"/(?:issues|pulls)/(\d+)(?:$|[/?#])")


def shape_issue(item: dict) -> dict:
    """Shape one REST issue/PR item for the ``github_issues`` upsert.

    The body is truncated to ``BODY_MAX_CHARS`` for the cache; references are
    extracted from the full text BEFORE this truncation (E19 change 2).
    """
    is_pr = "pull_request" in item
    issue_dict = {
        "number": item["number"],
        "title": item["title"],
        "state": item["state"],
        "author": (item.get("user") or {}).get("login", ""),
        "assignees": json.dumps([a["login"] for a in item.get("assignees", [])]),
        "labels": json.dumps([lbl["name"] for lbl in item.get("labels", [])]),
        "milestone_number": (item.get("milestone") or {}).get("number"),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
        "closed_at": item.get("closed_at"),
        "body": (item.get("body") or "")[:BODY_MAX_CHARS],
        "is_pull_request": 1 if is_pr else 0,
    }
    if is_pr:
        pr_data = item.get("pull_request") or {}
        issue_dict["pr_merged_at"] = pr_data.get("merged_at")
        issue_dict["pr_state"] = GitHubHarvester._determine_pr_state(item)
        issue_dict["pr_base_branch"] = ""
        issue_dict["pr_head_branch"] = ""
        issue_dict["pr_review_decision"] = ""
    return issue_dict


def shape_issues(items: list[dict]) -> list[dict]:
    return [shape_issue(item) for item in items]


def store_issue_references(store: GitStore, repo_id: int, owner: str,
                           repo: str, items: list[dict],
                           patterns: list[str] | None = None) -> int:
    """Extract title/body references from the FULL REST payload and store."""
    patterns = patterns or []
    stored = 0
    for item in items:
        number = item.get("number")
        if number is None:
            continue
        for field in ("title", "body"):
            text = item.get(field) or ""
            refs = extract_references(text, owner=owner, repo=repo,
                                      patterns=patterns)
            stored += store.replace_references(
                repo_id, int(number), field, "", refs)
    return stored


def store_comment_references(store: GitStore, repo_id: int, owner: str,
                             repo: str, comments: list[dict],
                             patterns: list[str] | None = None) -> int:
    """Extract references from issue/PR comments (source_field ``comment``)."""
    patterns = patterns or []
    stored = 0
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        url = comment.get("issue_url") or comment.get("html_url") or ""
        m = _ISSUE_NUMBER_IN_URL.search(str(url))
        if not m:
            continue
        number = int(m.group(1))
        cid = comment.get("id")
        source_id = (str(cid) if cid is not None
                     else f"c:{comment.get('created_at', '')}:{comment.get('updated_at', '')}")
        refs = extract_references(comment.get("body") or "", owner=owner,
                                  repo=repo, patterns=patterns)
        stored += store.replace_references(repo_id, number, "comment",
                                           source_id, refs)
    return stored


def _repo_access_status(client: GitHubClient, owner: str, repo: str) -> int | None:
    """Status of ``GET /repos/{owner}/{repo}``; None when it cannot be checked.

    A stand-in client without ``get_repo`` returns None so callers keep the
    legacy behaviour. Used before marking elements ``gone``: an inaccessible
    repo (403/404) is an access problem, never a deleted element.
    """
    get_repo = getattr(client, "get_repo", None)
    if not callable(get_repo):
        return None
    try:
        result = get_repo(owner, repo)
    except Exception:
        _log.warning("Repo access %s/%s: error inesperado", owner, repo,
                     exc_info=True)
        return 0
    if isinstance(result, tuple) and len(result) >= 2:
        try:
            return int(result[0] or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def repo_access_status(client: GitHubClient, owner: str,
                       repo: str) -> int | None:
    """Public alias used by the backfill before reading a repo."""
    return _repo_access_status(client, owner, repo)


def fetch_issue_hierarchy(store: GitStore, client: GitHubClient, repo_id: int,
                          owner: str, repo: str,
                          numbers: list[int],
                          synced_updated_at: dict[int, str] | None = None,
                          ) -> tuple[int, int]:
    """Fetch parent/sub-issues (GraphQL, batched) and store them as ``api`` refs.

    Returns ``(stored, failed_batches)``. Replaces each issue's ``api``
    references so rerunning is idempotent. With ``synced_updated_at``, each
    successfully stored element gets its per-element hierarchy marker; an
    issue GitHub does not return at all (deleted or converted to a PR) is
    marked processed with reason ``not_found`` so it leaves the pending list
    instead of consuming the poll cap every time.
    """
    stored = 0
    failed = 0
    batch = getattr(client, "ISSUE_HIERARCHY_BATCH", 25)
    absent_updated: dict[int, str] | None = None
    for i in range(0, len(numbers), batch):
        chunk = [int(n) for n in numbers[i:i + batch]]
        try:
            res = client.get_issue_hierarchy(owner, repo, chunk)
        except Exception:
            _log.warning("Issue hierarchy %s/%s: error inesperado", owner, repo,
                         exc_info=True)
            res = None
        if not isinstance(res, dict):
            failed += 1
            continue
        for n in chunk:
            info = res.get(n)
            if not isinstance(info, dict):
                updated = (synced_updated_at.get(n)
                           if synced_updated_at is not None else None)
                if updated is None:
                    if absent_updated is None:
                        try:
                            absent_updated = store.get_issue_updated_map(
                                repo_id)
                        except (AttributeError, TypeError):
                            absent_updated = {}
                    updated = absent_updated.get(n)
                if updated is not None:
                    store.mark_issue_hierarchy_synced(
                        repo_id, n, updated, reason="not_found")
                    _log.info("Issue hierarchy %s/%s#%s: GitHub no devolvió la"
                              " issue (borrada o convertida); marcada como"
                              " procesada (not_found)", owner, repo, n)
                continue
            refs: list[dict] = []
            parent = info.get("parent")
            if isinstance(parent, (tuple, list)) and len(parent) == 2:
                refs.append({"ref_type": "parent", "target_repo": parent[0],
                             "target_number": int(parent[1])})
            for sub in info.get("sub_issues") or []:
                if isinstance(sub, (tuple, list)) and len(sub) == 2:
                    refs.append({"ref_type": "sub_issue",
                                 "target_repo": sub[0],
                                 "target_number": int(sub[1])})
            store.replace_references(repo_id, n, "api", "", refs)
            if synced_updated_at is not None and n in synced_updated_at:
                store.mark_issue_hierarchy_synced(
                    repo_id, n, synced_updated_at[n])
            stored += 1
    return stored, failed


def _event_actor(event: dict) -> str | None:
    actor = event.get("actor")
    if isinstance(actor, dict):
        return actor.get("login")
    return actor if isinstance(actor, str) and actor else None


def _event_value(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        for key in ("name", "title", "value"):
            if value.get(key) is not None:
                return str(value[key])
        return None
    return str(value)


def parse_timeline_events(raw_events: list[dict]) -> list[dict]:
    """Normalize GitHub timeline events to MoolMesh's status history.

    Keeps closed, reopened and Project column/status changes (when the API
    reports them) with previous/new value, actor and date. Each event gets a
    deterministic ``event_id`` (GitHub's id when present) for idempotency.
    """
    out: list[dict] = []
    for event in raw_events or []:
        if not isinstance(event, dict):
            continue
        kind = str(event.get("event") or "").lower()
        occurred_at = event.get("created_at") or event.get("submitted_at") or ""
        if not occurred_at:
            continue
        event_type = field = None
        old_value = new_value = None
        if kind == "closed":
            event_type, field = "closed", ""
            old_value, new_value = "open", "closed"
        elif kind == "reopened":
            event_type, field = "reopened", ""
            old_value, new_value = "closed", "open"
        elif kind in ("project_v2_item_status_changed",
                      "moved_columns_in_project"):
            event_type = "status_changed"
            field_obj = event.get("field")
            if isinstance(field_obj, dict):
                field = field_obj.get("name")
            field = (field or event.get("field_name") or "Status")
            if kind == "moved_columns_in_project":
                new_value = _event_value(event.get("column_name"))
                old_value = _event_value(event.get("previous_column_name"))
            else:
                new_value = _event_value(
                    event.get("project_v2_item_status")
                    or event.get("status") or event.get("column_name"))
                old_value = _event_value(
                    event.get("previous_status")
                    or event.get("previous_status_name")
                    or event.get("previous_column_name"))
            if old_value is None and new_value is None:
                continue
        else:
            continue
        actor = _event_actor(event)
        raw_id = event.get("id")
        if raw_id is not None:
            event_id = str(raw_id)
        else:
            seed = "|".join(str(x) for x in (
                kind, occurred_at, actor or "", field or "",
                old_value or "", new_value or ""))
            event_id = "h:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()
        project_id = ""
        if event_type == "status_changed":
            raw_project = event.get("project_id")
            if raw_project is None and isinstance(event.get("project"), dict):
                raw_project = event["project"].get("id")
            project_id = str(raw_project or "")
        out.append({
            "event_id": event_id,
            "event_type": event_type,
            "field": field or "",
            "old_value": old_value,
            "new_value": new_value,
            "actor": actor,
            "occurred_at": occurred_at,
            "project_id": project_id,
            "source": "timeline",
        })
    return out


def parse_status_history_events(raw_events: list[dict] | None) -> list[dict]:
    """Normalize GraphQL ``ProjectV2ItemStatusChangedEvent`` nodes.

    Each node carries the Node ``id``, ``createdAt``, ``actor { login }``,
    ``previousStatus``/``status`` and ``project { id title }``. Stored as
    ``status_changed`` events on the ``Status`` field with
    ``source = 'graphql'`` (exact time and actor while GitHub records them).
    """
    out: list[dict] = []
    for event in raw_events or []:
        if not isinstance(event, dict):
            continue
        typename = str(event.get("__typename") or "")
        if typename and typename != "ProjectV2ItemStatusChangedEvent":
            continue
        occurred_at = event.get("createdAt") or event.get("created_at") or ""
        if not occurred_at:
            continue
        old_value = event.get("previousStatus")
        new_value = event.get("status")
        if old_value is None and new_value is None:
            continue
        actor_obj = event.get("actor")
        actor = (actor_obj.get("login") if isinstance(actor_obj, dict)
                 else event.get("actor") if isinstance(event.get("actor"), str)
                 else None)
        project_obj = event.get("project")
        project_id = ""
        if isinstance(project_obj, dict):
            project_id = str(project_obj.get("id") or "")
        elif event.get("project_id") is not None:
            project_id = str(event.get("project_id"))
        raw_id = event.get("id")
        if raw_id is not None:
            event_id = str(raw_id)
        else:
            seed = "|".join(("graphql", occurred_at, actor or "",
                             str(old_value or ""), str(new_value or ""),
                             project_id))
            event_id = "g:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()
        out.append({
            "event_id": event_id,
            "event_type": "status_changed",
            "field": "Status",
            "old_value": old_value,
            "new_value": new_value,
            "actor": actor,
            "occurred_at": occurred_at,
            "project_id": project_id,
            "source": "graphql",
        })
    return out


def _merge_status_history(timeline_events: list[dict],
                          status_events: list[dict] | None) -> list[dict]:
    """Combine REST timeline events with GraphQL status history.

    When the GraphQL read succeeded, its status events are authoritative and
    a REST ``status_changed`` describing the same transition (same field,
    values and second) is dropped. Closed/reopened and any non-status REST
    event stay. On a failed GraphQL read (``None``) the REST events are kept.
    """
    if status_events is None:
        return timeline_events

    def signature(ev: dict) -> tuple:
        return (ev.get("event_type") or "", ev.get("field") or "",
                ev.get("old_value"), ev.get("new_value"),
                _to_local_naive(ev.get("occurred_at") or ""))

    status_sigs = {signature(ev) for ev in status_events}
    merged = [ev for ev in timeline_events
              if not (ev.get("event_type") == "status_changed"
                      and signature(ev) in status_sigs)]
    merged.extend(status_events)
    return merged


def fetch_issue_events(store: GitStore, client: GitHubClient, repo_id: int,
                       owner: str, repo: str, numbers: list[int],
                       max_pages: int | None = None, *,
                       repo_accessible: bool | None = None,
                       pause: float = 0.0) -> tuple[int, int]:
    """Read and store the timeline of ``numbers`` (backfill or poll).

    Returns ``(synced_elements, failed_elements)``; events are idempotent
    (``INSERT OR IGNORE`` on a stable event id). A successful read marks the
    element as synced even when it has zero events. Before a 404/410 marks an
    element as ``gone`` the repo is checked (``GET /repos/{owner}/{repo}``):
    a 403/404 there is an access problem, so nothing is marked gone, the
    remaining elements stay pending and one clear warning is logged for the
    repo. A readable repo marks the element gone with reason ``not_found``;
    403/429 are transient and stay pending for a later retry.
    """
    synced = 0
    failed = 0
    repo_state = ("accessible" if repo_accessible is True else
                  "blocked" if repo_accessible is False else "unknown")
    blocked_status = None
    warned = False
    for idx, number in enumerate(numbers):
        if pause > 0 and idx > 0:
            time.sleep(pause)
        try:
            result = client.list_issue_timeline(owner, repo, int(number),
                                                max_pages=max_pages)
        except Exception:
            _log.warning("Issue timeline %s/%s#%s: error inesperado", owner,
                         repo, number, exc_info=True)
            failed += 1
            continue
        if not (isinstance(result, tuple) and len(result) == 2):
            failed += 1
            continue
        status, raw_events = result
        if status in (404, 410):
            if repo_state == "unknown":
                code = _repo_access_status(client, owner, repo)
                if code is None or code in (200, 304):
                    repo_state = "accessible"
                elif code in (403, 404):
                    repo_state = "blocked"
                    blocked_status = code
                else:
                    repo_state = "unconfirmed"
                    blocked_status = code
            if repo_state == "blocked":
                if not warned:
                    _log.warning(
                        "Repo %s/%s: HTTP %s — no access to the repo; no "
                        "element is marked gone and %d stay pending",
                        owner, repo, blocked_status, len(numbers) - idx)
                    warned = True
                break
            if repo_state == "unconfirmed":
                if not warned:
                    _log.warning(
                        "Repo %s/%s: could not confirm access (HTTP %s); "
                        "elements stay pending", owner, repo, blocked_status)
                    warned = True
                failed += 1
                continue
            try:
                newly_gone = store.mark_issue_events_gone(
                    repo_id, int(number), reason="not_found")
            except sqlite3.Error:
                _log.warning("Issue timeline %s/%s#%s: no se pudo marcar gone",
                             owner, repo, number, exc_info=True)
                failed += 1
                continue
            if newly_gone:
                _log.warning("Issue timeline %s/%s#%s: HTTP %s, elemento "
                             "marcado como gone (not_found); se deja de pedir",
                             owner, repo, number, status)
            synced += 1
            continue
        if status != 200 or raw_events is None:
            if status in (403, 429):
                _log.info("Issue timeline %s/%s#%s: HTTP %s transitorio;"
                          " se reintentará", owner, repo, number, status)
            failed += 1
            continue
        events = parse_timeline_events(raw_events)
        status_events: list[dict] | None = None
        status_synced = True
        status_getter = getattr(client, "get_issue_status_history", None)
        if callable(status_getter):
            try:
                raw_status = status_getter(owner, repo, int(number),
                                           max_pages=max_pages)
            except Exception:
                _log.warning("Issue status history %s/%s#%s: error inesperado",
                             owner, repo, number, exc_info=True)
                raw_status = None
            if raw_status is None:
                status_synced = False
                _log.info("Issue status history %s/%s#%s: lectura fallida;"
                          " queda pendiente para el próximo backfill",
                          owner, repo, number)
            else:
                status_events = parse_status_history_events(raw_status)
        events = _merge_status_history(events, status_events)
        try:
            store.upsert_issue_events(repo_id, int(number), events)
            store.mark_issue_events_synced(
                repo_id, int(number), len(events),
                status_synced=status_synced)
        except sqlite3.Error:
            _log.warning("Issue timeline %s/%s#%s: no se pudo guardar", owner,
                         repo, number, exc_info=True)
            failed += 1
            continue
        synced += 1
    return synced, failed


def parse_api_commits(items: list[dict], branch: str = "") -> list[dict]:
    """Map GitHub REST ``/commits`` items to ``git_commits`` rows.

    Mirrors the local git harvester's fields: sha, author name/email,
    normalized local-naive timestamp, subject, merge flag, branch, issue
    refs and Co-Authored-By detection (never the full message body).
    """
    out: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        sha = item.get("sha")
        commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
        if not sha or not commit:
            continue
        author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
        committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
        message = str(commit.get("message") or "")
        subject = message.splitlines()[0] if message else ""
        timestamp = author.get("date") or committer.get("date") or ""
        parents = item.get("parents") if isinstance(item.get("parents"), list) else []
        from hub.harvesters.git_harvester import GitHarvester
        issue_refs = GitHarvester._extract_issue_refs(message)
        ai_assisted, co_authors = GitHarvester._detect_ai_coauthor(message)
        stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
        # The REST list response usually has no per-file data; keep what the
        # payload gives (stats when present) and 0 otherwise.
        files_changed = len(item.get("files") or []) if isinstance(
            item.get("files"), list) else 0
        out.append({
            "sha": str(sha),
            "author_name": str(author.get("name") or ""),
            "author_email": str(author.get("email") or ""),
            "timestamp": GitHarvester._normalize_timestamp(str(timestamp)),
            "message": subject,
            "is_merge": len(parents) > 1,
            "branch": branch,
            "issue_refs": issue_refs,
            "co_authors": co_authors,
            "ai_assisted": ai_assisted,
            "files_changed": files_changed,
            "insertions": int(stats.get("additions") or 0),
            "deletions": int(stats.get("deletions") or 0),
        })
    return out


def fetch_remote_commits(store: GitStore, client: GitHubClient, repo_id: int,
                         owner: str, repo: str, *, etag: str | None = None,
                         branch: str = "", max_pages: int = 10,
                         ) -> tuple[int, str | None, int]:
    """Fetch default-branch commits via the API and store them idempotently.

    Returns ``(stored_new, etag, status)``; ``status`` 304 means unchanged.
    Null/None returns 0 stored and do not raise: commits are best effort.
    """
    if not hasattr(client, "list_commits"):
        return 0, etag, 0
    try:
        result = client.list_commits(owner, repo, etag=etag,
                                     max_pages=max_pages)
    except Exception:
        _log.warning("Remote commits %s/%s: error inesperado", owner, repo,
                     exc_info=True)
        return 0, etag, 0
    if not (isinstance(result, tuple) and len(result) == 3):
        return 0, etag, 0
    status, data, new_etag = result
    if status == 304:
        return 0, etag or new_etag, 304
    if status != 200 or not isinstance(data, list):
        return 0, etag, status
    commits = parse_api_commits(data, branch)
    stored = store.store_commits(repo_id, commits) if commits else 0
    return stored, new_etag or etag, status


def sync_repo_identity(store: GitStore, client: GitHubClient, repo_id: int,
                       repo_config, etag: str | None = None,
                       ) -> tuple[int, str | None, str | None]:
    """Store the repo's numeric GitHub id; follow a transfer/rename (#94).

    One ``GET /repos/{owner}/{repo}`` (GitHub redirects a moved repo, so the
    answer names its CURRENT ``owner/name``). When that differs from the
    registered name, the SAME ``repos`` row and config entry are updated —
    no new row, the issues/PRs/commits keep their ``repo_id``. A clone-less
    repo is re-keyed (``remote:``/``board:`` + new name); a code repo keeps
    its path. Nothing changes when another row already holds the id or the
    new key (a duplicate registration is reported, never merged).

    Returns ``(status, etag, new_path)``; ``new_path`` is set only on a
    rename.
    """
    from hub.config import keyed_repo_path, rename_repo_in_config, repo_has_git

    owner, repo = repo_config.owner, repo_config.repo
    status, data, new_etag = client.get_repo(owner, repo, etag=etag)
    if status != 200 or not data:
        return status, new_etag, None
    try:
        gid = int(data["id"])
        new_owner, new_repo = str(data["full_name"]).split("/", 1)
    except (KeyError, TypeError, ValueError):
        return 0, None, None
    other = store.get_repo_by_github_id(gid)
    if other is not None and other["id"] != repo_id:
        _log.warning("%s/%s y %s/%s son el mismo repo de GitHub (id %d); "
                     "quitá uno con mool repo remove", owner, repo,
                     other["owner"], other["repo_name"], gid)
        return status, new_etag, None
    if (new_owner.lower(), new_repo.lower()) == (owner.lower(), repo.lower()):
        store.set_github_identity(repo_id, gid, owner, repo)
        return status, new_etag, None
    new_key = None
    if not repo_has_git(repo_config):
        new_key = keyed_repo_path(repo_config.kind, new_owner, new_repo)
        clash = store.get_repo_id(new_key)
        if clash is not None and clash != repo_id:
            _log.warning("%s/%s ahora es %s/%s, que ya está registrado aparte;"
                         " quitá uno con mool repo remove", owner, repo,
                         new_owner, new_repo)
            store.set_github_identity(repo_id, gid, owner, repo)
            return status, new_etag, None
    store.set_github_identity(repo_id, gid, new_owner, new_repo, path=new_key)
    new_path = rename_repo_in_config(repo_config.path, new_owner, new_repo)
    _log.info("%s/%s ahora es %s/%s (id %d): historia conservada", owner,
              repo, new_owner, new_repo, gid)
    return status, new_etag, new_path or repo_config.path


def fetch_pr_stats(store: GitStore, client: GitHubClient, repo_id: int,
                   owner: str, repo: str, numbers: list[int]) -> tuple[int, int]:
    """Fetch and store stats for ``numbers`` in GraphQL batches (#80).

    Shared by the poll and ``mool repo backfill-pr-stats``. Returns
    ``(stored, failed_batches)``; a failed batch is logged and skipped.
    """
    stored = 0
    failed = 0
    batch = client.PR_STATS_BATCH
    for i in range(0, len(numbers), batch):
        chunk = numbers[i:i + batch]
        try:
            res = client.get_pr_stats(owner, repo, chunk)
        except Exception:
            _log.warning("PR stats %s/%s: error inesperado", owner, repo,
                         exc_info=True)
            res = None
        if res is None:
            failed += 1
            _log.info("PR stats %s/%s: la llamada falló; %d PRs quedan sin "
                      "stats", owner, repo, len(chunk))
            continue
        if res:
            try:
                store.upsert_pr_stats(repo_id, list(res.values()))
            except sqlite3.Error:
                failed += 1
                _log.warning("PR stats %s/%s: no se pudieron guardar", owner,
                             repo, exc_info=True)
                continue
            stored += len(res)
    return stored, failed
