"""Cliente GitHub API — REST + GraphQL, zero dependencies."""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from hub import USER_AGENT
from hub.log import get as get_logger

_log = get_logger("GitHubClient")


class GitHubClient:
    """Zero-dependency GitHub API client using urllib.

    Soporta:
    - REST con ETags (conditional requests, 304 no cuenta contra rate limit)
    - GraphQL para Projects v2
    - Rate limit tracking automático
    """

    BASE_URL = "https://api.github.com"
    GRAPHQL_URL = "https://api.github.com/graphql"

    # Reintentos para errores de red transitorios (IncompleteRead, reset,
    # timeout). Los errores HTTP 4xx/5xx no se reintentan.
    MAX_RETRIES = 2
    RETRY_BACKOFF = 1.0  # segundos; escala linealmente por intento

    def __init__(self, token: str | None = None,
                 min_remaining: int = 0):
        self._token = token
        self._rate_remaining: int = 5000
        self._rate_reset: float = 0
        # REST quota floor (0 = never pause, today's behavior).
        self._min_remaining: int = max(0, int(min_remaining or 0))
        self._rest_remaining: int | None = None
        self._rest_reset: float = 0.0
        self._rest_logged_reset: float | None = None
        # Last top updated_at per repo; the issues poll stops paging once a
        # full page reaches items older than it (sorted updated desc).
        self._issues_latest: dict[tuple[str, str], str] = {}

    # --- Low-level ---

    def _track_rest_limit(self, headers: dict) -> None:
        remaining = headers.get("X-RateLimit-Remaining")
        if remaining is not None:
            try:
                self._rest_remaining = int(remaining)
            except (TypeError, ValueError):
                pass
        reset = headers.get("X-RateLimit-Reset")
        if reset is not None:
            try:
                self._rest_reset = float(reset)
            except (TypeError, ValueError):
                pass

    def _wait_for_rest_quota(self) -> None:
        """Pause until the reset when the last REST response fell below
        ``min_remaining``. No-op with the default 0."""
        if self._min_remaining <= 0 or self._rest_remaining is None:
            return
        if self._rest_remaining >= self._min_remaining:
            return
        wait = self._rest_reset - time.time()
        if wait <= 0:
            return
        if self._rest_logged_reset != self._rest_reset:
            self._rest_logged_reset = self._rest_reset
            _log.info("GitHub REST quota %d below min_remaining %d; "
                      "pausing %.0f s until reset", self._rest_remaining,
                      self._min_remaining, wait)
        time.sleep(wait + 1.0)
        self._rest_remaining = None

    def _request(self, method: str, url: str,
                 body: bytes | None = None,
                 headers: dict | None = None,
                 timeout: int = 15,
                 rest: bool = True) -> tuple[int, dict, bytes]:
        """Raw HTTP request via urllib.request.

        Returns (status_code, response_headers_dict, response_body_bytes).
        Maneja rate limit headers automáticamente. ``rest=False`` for GraphQL
        (separate quota, never REST-paced).
        """
        hdrs = {
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        }
        if self._token:
            hdrs["Authorization"] = f"Bearer {self._token}"
        if headers:
            hdrs.update(headers)
        if rest:
            self._wait_for_rest_quota()

        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        for attempt in range(self.MAX_RETRIES + 1):
            try:
                resp = urllib.request.urlopen(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                # Respuesta HTTP válida (4xx/5xx): no se reintenta
                status = e.code
                resp_headers = dict(e.headers)
                try:
                    resp_body = e.read()
                except (http.client.HTTPException, OSError, TimeoutError):
                    resp_body = b""
                break
            except (urllib.error.URLError, http.client.HTTPException,
                    OSError, TimeoutError) as e:
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_BACKOFF * (attempt + 1))
                    continue
                _log.debug("GitHub API network error: %s %s — %s", method, url, e)
                return 0, {}, b""  # Network error
            status = resp.status
            resp_headers = dict(resp.headers)
            try:
                resp_body = resp.read()
            except (http.client.HTTPException, OSError, TimeoutError) as e:
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_BACKOFF * (attempt + 1))
                    continue
                # Body truncado tras un urlopen exitoso. Se reporta como error
                # de red (0) y no como 200 vacío: devolver el ETag nuevo con
                # body vacío haría que el caller lo guarde y los siguientes
                # polls reciban 304 sin haber sincronizado nunca los datos.
                _log.debug("GitHub API truncated body: %s %s — %s", method, url, e)
                return 0, {}, b""
            break

        # Track rate limit
        if "X-RateLimit-Remaining" in resp_headers:
            try:
                self._rate_remaining = int(resp_headers["X-RateLimit-Remaining"])
            except ValueError:
                pass
        if rest:
            self._track_rest_limit(resp_headers)

        return status, resp_headers, resp_body

    def rest_get(self, path: str, params: dict | None = None,
                 etag: str | None = None) -> tuple[int, Any, str | None]:
        """GET con ETag support.

        Returns (status, parsed_json_or_None, new_etag_or_None).
        - 200 = data changed, new ETag
        - 304 = not modified (no cuenta contra rate limit)
        - 0   = network error
        """
        url = f"{self.BASE_URL}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)

        headers = {}
        if etag:
            headers["If-None-Match"] = etag

        status, resp_headers, body = self._request("GET", url, headers=headers)

        if status == 304:
            return 304, None, etag
        if status == 200:
            new_etag = resp_headers.get("ETag")
            data = None
            if body:
                try:
                    data = json.loads(body)
                except json.JSONDecodeError as e:
                    _log.debug("GitHub API JSON inválido en %s: %s", path, e)
                    return 0, None, None
            return 200, data, new_etag

        return status, None, None

    def graphql(self, query: str, variables: dict | None = None,
                allow_partial: bool = False) -> dict | None:
        """Execute GraphQL query.

        Returns parsed response dict or None on error. With ``allow_partial``
        a response carrying both ``data`` and ``errors`` (e.g. one aliased
        field NOT_FOUND) returns the data; the failed fields come back null.
        """
        payload = {"query": query}
        if variables:
            payload["variables"] = variables

        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}

        status, _, resp_body = self._request(
            "POST", self.GRAPHQL_URL, body=body, headers=headers, rest=False
        )

        if status == 200 and resp_body:
            try:
                result = json.loads(resp_body)
            except json.JSONDecodeError as e:
                _log.debug("GitHub GraphQL JSON inválido: %s", e)
                return None
            if "errors" in result:
                if allow_partial and isinstance(result.get("data"), dict):
                    return result["data"]
                return None  # GraphQL error
            return result.get("data")
        return None

    # --- High-level REST ---

    def list_issues(self, owner: str, repo: str, state: str = "all",
                    since: str | None = None, per_page: int = 100,
                    etag: str | None = None,
                    max_pages: int | None = 10) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/issues con filtros, paginado.

        Retorna issues Y pull requests (GitHub API las mezcla).
        El campo 'pull_request' indica si es PR.

        El ETag aplica solo a la primera página (suficiente: los issues
        vienen ordenados por updated desc, si la página 1 no cambió no
        cambió nada). Las siguientes se piden hasta max_pages mientras
        cada página venga llena. ``max_pages=None`` → sin tope: historial
        completo (``repo sync --all``, #59 — el poll incremental se queda
        en el default de 10 páginas).
        """
        path = f"/repos/{owner}/{repo}/issues"
        params = {"state": state, "per_page": per_page, "sort": "updated", "direction": "desc"}
        if since:
            params["since"] = since

        status, data, new_etag = self.rest_get(path, params, etag)
        if status != 200 or not isinstance(data, list):
            return status, data, new_etag

        # A changed page is sorted updated desc: once a full page reaches
        # items strictly older than the previous top updated_at, every later
        # page is unchanged too, so stop instead of re-reading up to 10 pages
        # on every changed poll (backfill with max_pages=None still reads all).
        previous_top = (None if max_pages is None
                        else self._issues_latest.get((owner, repo)))

        def reached_known(items: list) -> bool:
            if not previous_top or not items:
                return False
            last = items[-1]
            updated = (str(last.get("updated_at") or "")
                       if isinstance(last, dict) else "")
            return bool(updated) and updated < previous_top

        all_items = list(data)
        page = 2
        while (len(data) == per_page
               and (max_pages is None or page <= max_pages)):
            if reached_known(data):
                break
            page_params = dict(params)
            page_params["page"] = page
            page_status, data, _ = self.rest_get(path, page_params)
            if page_status != 200 or not isinstance(data, list) or not data:
                break  # Error o fin: se retorna lo acumulado hasta aquí
            all_items.extend(data)
            page += 1

        if max_pages is not None and all_items:
            top = max((str(item.get("updated_at") or "")
                       for item in all_items if isinstance(item, dict)),
                      default="")
            if top:
                self._issues_latest[(owner, repo)] = top

        return 200, all_items, new_etag

    def get_repo(self, owner: str, repo: str,
                 etag: str | None = None) -> tuple[int, dict | None, str | None]:
        """GET /repos/{owner}/{repo} — the repo's numeric ``id`` and its
        current ``owner/name`` (#94). GitHub redirects a renamed or
        transferred repo, so the answer carries the NEW ``full_name``. With an
        ETag an unchanged repo is a 304, which does not count against the
        rate limit.
        """
        status, data, new_etag = self.rest_get(f"/repos/{owner}/{repo}",
                                               etag=etag)
        if status == 200 and not isinstance(data, dict):
            return 0, None, None
        return status, data, new_etag

    # Lower bound of the rate budget ``list_owner_repos`` leaves untouched:
    # the issues poll of every registered repo shares the same 5000/h.
    OWNER_LIST_RATE_FLOOR = 100

    def list_owner_repos(self, owner: str, max_repos: int = 300,
                         per_page: int = 100) -> tuple[int, list[dict], bool]:
        """Repos of an organization OR a personal account (#94), paginated.

        Tries ``/orgs/{owner}/repos`` and falls back to
        ``/users/{owner}/repos`` on a 404 (the owner is a user). Stops at
        ``max_repos``, at the last page, or when the remaining rate budget
        drops under ``OWNER_LIST_RATE_FLOOR``. Returns ``(status, repos,
        truncated)``: ``status`` is that of the first page (200 on success),
        ``truncated`` is True when more repos may exist past the stop.
        """
        max_repos = max(1, int(max_repos))
        per_page = max(1, min(int(per_page), 100))
        params = {"per_page": per_page, "sort": "full_name", "type": "all"}
        status, data, _ = self.rest_get(f"/orgs/{owner}/repos", params)
        base = f"/orgs/{owner}/repos"
        if status == 404:
            params = {"per_page": per_page, "sort": "full_name",
                      "type": "owner"}
            status, data, _ = self.rest_get(f"/users/{owner}/repos", params)
            base = f"/users/{owner}/repos"
        if status != 200 or not isinstance(data, list):
            return status, [], False
        repos = list(data)
        page = 2
        truncated = False
        while len(data) == per_page:
            if len(repos) >= max_repos:
                truncated = True
                break
            if self._rate_remaining < self.OWNER_LIST_RATE_FLOOR:
                truncated = True
                break
            page_status, data, _ = self.rest_get(base, {**params, "page": page})
            if page_status != 200 or not isinstance(data, list):
                truncated = True
                break
            if not data:
                break
            repos.extend(data)
            page += 1
        if len(repos) > max_repos:
            repos = repos[:max_repos]
            truncated = True
        return 200, repos, truncated

    def list_pulls(self, owner: str, repo: str, state: str = "all",
                   per_page: int = 100) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/pulls — PRs con review info."""
        params = {"state": state, "per_page": per_page, "sort": "updated", "direction": "desc"}
        return self.rest_get(f"/repos/{owner}/{repo}/pulls", params)

    def list_milestones(self, owner: str, repo: str,
                        state: str = "all", etag: str | None = None,
                        ) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/milestones (ETag conditional)."""
        params = {"state": state, "sort": "due_on", "direction": "asc"}
        return self.rest_get(f"/repos/{owner}/{repo}/milestones", params, etag)

    def get_pr_reviews(self, owner: str, repo: str,
                       pr_number: int) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/pulls/{pr_number}/reviews."""
        return self.rest_get(f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews")

    # --- High-level GraphQL ---

    # PRs per GraphQL query (aliased fields) and closing refs read per PR.
    PR_STATS_BATCH = 25
    PR_CLOSING_REFS_FIRST = 50

    def get_pr_stats(self, owner: str, repo: str,
                     numbers: list[int]) -> dict[int, dict] | None:
        """Additions/deletions/changed files + closing references (#80).

        One GraphQL query for up to ``PR_STATS_BATCH`` PRs (aliased
        ``pullRequest`` fields — about 1 point of the GraphQL budget).
        Returns ``{number: {number, additions, deletions, changed_files,
        updated_at, closing_refs: [(issue_repo, n)], closing_refs_total}}``;
        a number GitHub does not resolve as a PR is absent. ``None`` when the
        call failed (network, auth, rate limit): the caller keeps going.
        """
        nums = [int(n) for n in numbers][: self.PR_STATS_BATCH]
        if not nums:
            return {}
        fields = "\n".join(
            f"""p{n}: pullRequest(number: {n}) {{
              number additions deletions changedFiles updatedAt
              closingIssuesReferences(first: {self.PR_CLOSING_REFS_FIRST}) {{
                totalCount
                nodes {{ number repository {{ nameWithOwner }} }}
              }}
            }}"""
            for n in nums
        )
        query = ("query($owner: String!, $repo: String!) {"
                 " repository(owner: $owner, name: $repo) {"
                 f" {fields} }} }}")
        data = self.graphql(query, {"owner": owner, "repo": repo},
                            allow_partial=True)
        if not data or not isinstance(data.get("repository"), dict):
            return None
        out: dict[int, dict] = {}
        for n in nums:
            pr = data["repository"].get(f"p{n}")
            if not isinstance(pr, dict):
                continue
            refs_obj = pr.get("closingIssuesReferences") or {}
            refs = []
            for node in refs_obj.get("nodes") or []:
                name = ((node or {}).get("repository") or {}).get("nameWithOwner")
                if name and node.get("number") is not None:
                    refs.append((name, int(node["number"])))
            out[n] = {
                "number": n,
                "additions": int(pr.get("additions") or 0),
                "deletions": int(pr.get("deletions") or 0),
                "changed_files": int(pr.get("changedFiles") or 0),
                "updated_at": pr.get("updatedAt"),
                "closing_refs": refs,
                "closing_refs_total": int(refs_obj.get("totalCount") or len(refs)),
            }
        return out

    def get_repo_projects_v2(self, owner: str, repo: str) -> list[dict]:
        """Lista Projects v2 de un repo.

        Query documentada en PHASE0_RESULTS.md sección 2.
        """
        query = """
        query($owner: String!, $repo: String!) {
          repository(owner: $owner, name: $repo) {
            projectsV2(first: 10) {
              nodes { id title number }
            }
          }
        }"""
        data = self.graphql(query, {"owner": owner, "repo": repo})
        if data:
            return data.get("repository", {}).get("projectsV2", {}).get("nodes", [])
        return []

    def get_project_items(self, project_id: str,
                          after: str | None = None) -> tuple[list[dict], str | None, bool]:
        """Obtiene items de un Project v2 con status.

        Query documentada en PHASE0_RESULTS.md sección 2.
        Returns (items, end_cursor, has_next_page).
        """
        query = """
        query($projectId: ID!, $after: String) {
          node(id: $projectId) {
            ... on ProjectV2 {
              items(first: 100, after: $after) {
                nodes {
                  id
                  fieldValues(first: 10) {
                    nodes {
                      ... on ProjectV2ItemFieldSingleSelectValue {
                        name
                        field { ... on ProjectV2SingleSelectField { name } }
                      }
                    }
                  }
                  content {
                    ... on Issue { title number state
                      assignees(first: 5) { nodes { login } }
                    }
                    ... on PullRequest { title number state merged
                      assignees(first: 5) { nodes { login } }
                    }
                    ... on DraftIssue { title id }
                  }
                }
                pageInfo { hasNextPage endCursor }
              }
            }
          }
        }"""
        variables = {"projectId": project_id}
        if after:
            variables["after"] = after

        data = self.graphql(query, variables)
        if not data or "node" not in data:
            return [], None, False

        items_data = data["node"].get("items", {})
        nodes = items_data.get("nodes", [])
        page_info = items_data.get("pageInfo", {})

        # Parse items — extraer status del field "Status"
        items = []
        for node in nodes:
            content = node.get("content", {})
            if not content:
                continue

            # Buscar campo "Status" en fieldValues
            status = None
            for fv in node.get("fieldValues", {}).get("nodes", []):
                field_info = fv.get("field", {})
                if field_info.get("name", "").lower() == "status":
                    status = fv.get("name")
                    break

            # Determinar tipo de contenido
            if "number" in content and "merged" in content:
                content_type = "PullRequest"
            elif "number" in content:
                content_type = "Issue"
            else:
                content_type = "DraftIssue"

            items.append({
                "item_id": node["id"],
                "content_type": content_type,
                "content_number": content.get("number"),
                "title": content.get("title", ""),
                "state": content.get("state", ""),
                "status": status,
                "assignees": [a["login"] for a in content.get("assignees", {}).get("nodes", [])],
            })

        return items, page_info.get("endCursor"), page_info.get("hasNextPage", False)

    @property
    def rate_remaining(self) -> int:
        return self._rate_remaining
