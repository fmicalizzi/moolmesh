"""GitHub API harvester — polling adaptativo para Issues, PRs, Milestones, Projects."""
from __future__ import annotations

import collections
import json
import sqlite3
import threading
import time

from hub.cache.git_store import GitStore, _to_local_naive
from hub.config import exclusions_of
from hub.integrations.github_client import GitHubClient
from hub.log import get as get_logger

_log = get_logger("GitHubHarvester")


class GitHubHarvester:
    """Polls GitHub API para repos registrados.

    Tres threads con intervalos diferentes (los de REST son configurables):
    - Issues/PRs: cada 15s por defecto ([github] issues_interval_seconds;
      un 304 no gasta cuota)
    - Milestones: cada 60s ([github] milestones_interval_seconds)
    - Projects v2: cada 60s
    """

    ISSUE_PR_INTERVAL: float = 15.0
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

    def start(self) -> None:
        self._running = True
        self._stop_event.clear()
        # Thread 1: Issues/PRs (15s)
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
                self._poll_all_repos(self._poll_milestones)
            except Exception:
                _log.warning("Error polling milestones", exc_info=True)
            self._stop_event.wait(self._milestones_interval_seconds())

    def _loop_projects(self) -> None:
        while self._running:
            try:
                self._poll_all_repos(self._poll_projects)
            except Exception:
                _log.warning("Error polling projects", exc_info=True)
            self._stop_event.wait(self.PROJECT_INTERVAL)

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
        if status == 304 or data is None:
            return  # Sin cambios

        # Cached PR updated_at before the upsert: what is new/updated (#80)
        prev_prs = self._store.get_pr_updated_map(repo_id)

        # Separar issues y PRs, enriquecer PRs con review info
        issues = []
        for item in data:
            is_pr = "pull_request" in item
            issue_dict = {
                "number": item["number"],
                "title": item["title"],
                "state": item["state"],
                "author": item.get("user", {}).get("login", ""),
                "assignees": json.dumps([a["login"] for a in item.get("assignees", [])]),
                "labels": json.dumps([lbl["name"] for lbl in item.get("labels", [])]),
                "milestone_number": item.get("milestone", {}).get("number") if item.get("milestone") else None,
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
                "closed_at": item.get("closed_at"),
                "body": (item.get("body") or "")[:500],  # Truncar para no inflar SQLite
                "is_pull_request": 1 if is_pr else 0,
            }

            if is_pr:
                # Determinar estado del PR
                pr_data = item.get("pull_request", {})
                issue_dict["pr_merged_at"] = pr_data.get("merged_at")
                issue_dict["pr_state"] = self._determine_pr_state(item)
                # head/base branches no vienen en /issues, se rellenan si disponibles
                issue_dict["pr_base_branch"] = ""
                issue_dict["pr_head_branch"] = ""
                issue_dict["pr_review_decision"] = ""

            issues.append(issue_dict)

        self._store.upsert_issues(repo_id, issues)
        try:
            self._sync_pr_stats(repo_id, owner, repo, data, prev_prs)
        except Exception:
            # Best effort (#80): the issues/PRs are stored; stats can wait.
            _log.warning("PR stats %s/%s: error inesperado", owner, repo,
                         exc_info=True)

        # Push cambios significativos a SSE
        if self._sse_buffer is not None and issues:
            self._sse_buffer.append({
                "type": "github_update",
                "subtype": "issues_prs",
                "repo": f"{owner}/{repo}",
                "count": len(issues),
            })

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

    def _poll_projects(self, repo_id: int, owner: str, repo: str) -> None:
        """Fetch Projects v2 via GraphQL."""
        projects = self._client.get_repo_projects_v2(owner, repo)
        if not projects:
            return

        for project in projects:
            project_id = project["id"]
            project_title = project["title"]

            # Fetch all items (paginated)
            all_items = []
            cursor = None
            while True:
                items, next_cursor, has_next = self._client.get_project_items(
                    project_id, after=cursor
                )
                for item in items:
                    item["project_title"] = project_title
                all_items.extend(items)
                if not has_next:
                    break
                cursor = next_cursor

            self._store.upsert_project_items(repo_id, all_items)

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
