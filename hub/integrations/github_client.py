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


def _parse_project_field_value(fv: dict) -> dict | None:
    """One Projects v2 field value → ``{name, type, value, ...}``.

    Covers single select, iteration, date, number and text. The
    ``__typename`` fragment is preferred; the key-based fallback keeps older
    recorded responses (without ``__typename``) working.
    """
    if not isinstance(fv, dict):
        return None
    field = fv.get("field") if isinstance(fv.get("field"), dict) else {}
    name = field.get("name") or fv.get("field_name") or ""
    typename = fv.get("__typename") or ""
    is_iteration = typename.endswith("IterationValue") or (
        not typename and ("iterationId" in fv or
                          ("title" in fv and "startDate" in fv)))
    is_date = typename.endswith("DateValue") or (
        not typename and "date" in fv)
    is_number = typename.endswith("NumberValue") or (
        not typename and "number" in fv)
    is_text = typename.endswith("TextValue") or (
        not typename and "text" in fv)
    is_single = typename.endswith("SingleSelectValue") or (
        not typename and "name" in fv and not (is_iteration or is_date
                                               or is_number or is_text))
    if is_single:
        return {"name": name, "type": "single_select", "value": fv.get("name")}
    if is_iteration:
        return {"name": name, "type": "iteration", "value": fv.get("title"),
                "iteration_id": fv.get("iterationId"),
                "start_date": fv.get("startDate"),
                "duration": fv.get("duration")}
    if is_date:
        return {"name": name, "type": "date", "value": fv.get("date"),
                "date": fv.get("date")}
    if is_number:
        return {"name": name, "type": "number", "value": fv.get("number")}
    if is_text:
        return {"name": name, "type": "text", "value": fv.get("text")}
    return None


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
                 owner_tokens: dict[str, str] | None = None,
                 min_remaining: int = 0):
        self._token = token or ""
        # E20 change 4: per-owner tokens (owner case-insensitive). An owner
        # without an entry falls back to the single global token.
        self._owner_tokens: dict[str, str] = {
            str(k).strip().lower(): str(v)
            for k, v in (owner_tokens or {}).items()
            if str(k).strip() and v
        }
        self._project_owners: dict[str, str] = {}
        self._item_owners: dict[str, str] = {}
        self._rate_remaining: int = 5000
        self._rate_reset: float = 0
        # REST quota floor per token (0 = never pause, today's behavior).
        self._min_remaining: int = max(0, int(min_remaining or 0))
        self._rest_limits: dict[str, dict[str, Any]] = {}
        self._rest_pause_logged: set[tuple[str, float]] = set()
        # Last top updated_at per repo; the issues poll stops paging once a
        # page reaches items older than it (sorted updated desc). Comments
        # use the same stop (``_comments_latest``).
        self._issues_latest: dict[tuple[str, str], str] = {}
        self._comments_latest: dict[tuple[str, str], str] = {}
        # GraphQL quota per token: remaining/reset from the response headers,
        # the timestamp until which the quota is exhausted, and a short
        # description of the last error (never the token or its value).
        self._graphql_limits: dict[str, dict[str, Any]] = {}

    def token_for_owner(self, owner: str | None = None) -> str:
        """The token used for ``owner`` (falls back to the global token)."""
        if owner:
            token = self._owner_tokens.get(str(owner).strip().lower())
            if token:
                return token
        return self._token

    # --- Low-level ---

    def _update_rest_limit(self, token: str, headers: dict) -> None:
        state = self._rest_limits.setdefault(
            token, {"remaining": None, "reset": 0.0})
        remaining = self._header(headers, "X-RateLimit-Remaining")
        if remaining is not None:
            try:
                state["remaining"] = int(remaining)
            except (TypeError, ValueError):
                pass
        reset = self._header(headers, "X-RateLimit-Reset")
        if reset is not None:
            try:
                state["reset"] = float(reset)
            except (TypeError, ValueError):
                pass

    def _wait_for_rest_quota(self, token: str) -> None:
        """Pause until the reset when the last REST response fell below
        ``min_remaining``. No-op with the default 0."""
        if self._min_remaining <= 0:
            return
        state = self._rest_limits.get(token)
        if not state or state.get("remaining") is None:
            return
        remaining = int(state["remaining"])
        if remaining >= self._min_remaining:
            return
        reset = float(state.get("reset") or 0.0)
        wait = reset - time.time()
        if wait <= 0:
            return
        key = (token, reset)
        if key not in self._rest_pause_logged:
            self._rest_pause_logged.add(key)
            _log.info("GitHub REST quota %d below min_remaining %d; "
                      "pausing %.0f s until reset", remaining,
                      self._min_remaining, wait)
        time.sleep(wait + 1.0)
        state["remaining"] = None

    def _request(self, method: str, url: str,
                 body: bytes | None = None,
                 headers: dict | None = None,
                 timeout: int = 15,
                 token: str | None = None,
                 rest: bool = True) -> tuple[int, dict, bytes]:
        """Raw HTTP request via urllib.request.

        Returns (status_code, response_headers_dict, response_body_bytes).
        Maneja rate limit headers automáticamente. ``token`` selects the
        Authorization header for this request (default: the global token).
        ``rest=False`` for GraphQL (separate quota, never REST-paced).
        """
        hdrs = {
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        }
        auth_token = self._token if token is None else token
        if auth_token:
            hdrs["Authorization"] = f"Bearer {auth_token}"
        if headers:
            hdrs.update(headers)
        if rest:
            self._wait_for_rest_quota(auth_token)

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

        # Track rate limit (header names are case-insensitive)
        remaining = self._header(resp_headers, "X-RateLimit-Remaining")
        if remaining is not None:
            try:
                self._rate_remaining = int(remaining)
            except ValueError:
                pass
        if rest:
            self._update_rest_limit(auth_token, resp_headers)

        return status, resp_headers, resp_body

    @staticmethod
    def _owner_from_path(path: str) -> str | None:
        parts = [p for p in path.split("?", 1)[0].split("/") if p]
        if len(parts) >= 2 and parts[0] in ("repos", "orgs", "users"):
            return parts[1]
        return None

    def rest_get(self, path: str, params: dict | None = None,
                 etag: str | None = None,
                 owner: str | None = None) -> tuple[int, Any, str | None]:
        """GET con ETag support.

        Returns (status, parsed_json_or_None, new_etag_or_None).
        - 200 = data changed, new ETag
        - 304 = not modified (no cuenta contra rate limit)
        - 0   = network error

        The owner is read from ``/repos/<owner>/...``, ``/orgs/<owner>/...``
        or ``/users/<owner>/...`` to pick that owner's token when configured.
        """
        url = f"{self.BASE_URL}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)

        headers = {}
        if etag:
            headers["If-None-Match"] = etag

        owner = owner or self._owner_from_path(path)
        token = self.token_for_owner(owner) if owner else self._token
        status, resp_headers, body = self._request(
            "GET", url, headers=headers, token=token)

        if status == 304:
            return 304, None, etag
        if status == 200:
            new_etag = self._header(resp_headers, "ETag")
            data = None
            if body:
                try:
                    data = json.loads(body)
                except json.JSONDecodeError as e:
                    _log.debug("GitHub API JSON inválido en %s: %s", path, e)
                    return 0, None, None
            return 200, data, new_etag

        return status, None, None

    @staticmethod
    def _header(headers: dict | None, name: str) -> str | None:
        target = name.lower()
        for key, value in (headers or {}).items():
            if str(key).lower() == target:
                return None if value is None else str(value)
        return None

    def _gql_state(self, token: str) -> dict[str, Any]:
        state = self._graphql_limits.get(token)
        if state is None:
            state = {"remaining": None, "reset": 0.0,
                     "limited_until": 0.0, "last_error": ""}
            self._graphql_limits[token] = state
        return state

    def _update_gql_headers(self, state: dict[str, Any],
                            headers: dict | None) -> None:
        if not headers:
            return
        remaining = self._header(headers, "X-RateLimit-Remaining")
        if remaining is not None:
            try:
                state["remaining"] = int(remaining)
            except (TypeError, ValueError):
                pass
        reset = self._header(headers, "X-RateLimit-Reset")
        if reset is not None:
            try:
                state["reset"] = float(reset)
            except (TypeError, ValueError):
                pass
        now = time.time()
        if state.get("remaining") == 0 and state.get("reset", 0.0) > now:
            state["limited_until"] = max(state.get("limited_until", 0.0),
                                         float(state["reset"]))

    @staticmethod
    def _graphql_error_text(errors: list) -> str:
        parts: list[str] = []
        for err in errors or []:
            if not isinstance(err, dict):
                continue
            msg = str(err.get("message") or "").strip()
            kind = str(err.get("type") or err.get("code") or "").strip()
            if kind and msg:
                parts.append(f"{kind}: {msg}")
            elif msg or kind:
                parts.append(msg or kind)
        text = "; ".join(parts)
        return text[:300]

    @staticmethod
    def _is_rate_limit_error(errors: list) -> bool:
        for err in errors or []:
            if not isinstance(err, dict):
                continue
            kind = str(err.get("type") or "").upper()
            code = str(err.get("code") or "").lower()
            msg = str(err.get("message") or "").lower()
            if (kind == "RATE_LIMIT" or code == "graphql_rate_limit"
                    or "rate limit" in msg
                    or "api rate limit exceeded" in msg):
                return True
        return False

    def graphql_blocked_seconds(self, owner: str | None = None) -> float:
        """Seconds left before the GraphQL quota window resets (0 if usable).

        With ``owner`` it looks at that owner's token; without it, at every
        token this client can use. Exhaustion is remembered from the response
        headers and from GraphQL ``RATE_LIMIT`` errors, so a caller can wait
        instead of retrying every poll.
        """
        if owner is not None:
            tokens = [self.token_for_owner(owner)]
        else:
            tokens = [self._token, *self._owner_tokens.values()]
        now = time.time()
        wait = 0.0
        for token in tokens:
            state = self._graphql_limits.get(token)
            if not state:
                continue
            until = float(state.get("limited_until") or 0.0)
            if state.get("remaining") == 0:
                until = max(until, float(state.get("reset") or 0.0))
            wait = max(wait, until - now)
        return max(0.0, wait)

    def graphql_remaining(self, owner: str | None = None) -> int | None:
        """Last GraphQL ``remaining`` seen for the owner's token (or None)."""
        token = self.token_for_owner(owner) if owner else self._token
        state = self._graphql_limits.get(token)
        return state.get("remaining") if state else None

    def graphql_last_error(self, owner: str | None = None) -> str:
        """Short description of the last GraphQL failure, empty on success."""
        token = self.token_for_owner(owner) if owner else self._token
        state = self._graphql_limits.get(token)
        return str(state.get("last_error") or "") if state else ""

    def graphql(self, query: str, variables: dict | None = None,
                allow_partial: bool = False,
                owner: str | None = None) -> dict | None:
        """Execute GraphQL query.

        Returns parsed response dict or None on error. With ``allow_partial``
        a response carrying both ``data`` and ``errors`` (e.g. one aliased
        field NOT_FOUND) returns the data; the failed fields come back null.
        The token is chosen from ``owner``, or the ``owner``/``login`` query
        variable when present (per-owner tokens, E20 change 4).

        A ``RATE_LIMIT`` error (or a ``remaining: 0`` header) is remembered
        per token until the quota resets (``graphql_blocked_seconds``), and
        the error reason is kept in ``graphql_last_error`` without including
        the token.
        """
        payload = {"query": query}
        if variables:
            payload["variables"] = variables

        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}

        if owner is None and isinstance(variables, dict):
            owner = variables.get("owner") or variables.get("login")
        token = self.token_for_owner(owner) if owner else self._token
        state = self._gql_state(token)
        now = time.time()
        if (float(state.get("limited_until") or 0.0) > now
                or (state.get("remaining") == 0
                    and float(state.get("reset") or 0.0) > now)):
            if not state.get("last_error"):
                state["last_error"] = "GraphQL rate limit (waiting for reset)"
            return None
        status, resp_headers, resp_body = self._request(
            "POST", self.GRAPHQL_URL, body=body, headers=headers, token=token,
            rest=False
        )
        self._update_gql_headers(state, resp_headers)

        if status != 200 or not resp_body:
            state["last_error"] = (f"HTTP {status}" if status
                                   else "network error")
            return None
        try:
            result = json.loads(resp_body)
        except json.JSONDecodeError as e:
            state["last_error"] = "invalid JSON"
            _log.debug("GitHub GraphQL JSON inválido: %s", e)
            return None
        errors = result.get("errors") if isinstance(result, dict) else None
        if errors:
            state["last_error"] = self._graphql_error_text(errors) or (
                "GraphQL error")
            if self._is_rate_limit_error(errors):
                now = time.time()
                until = float(state.get("reset") or 0.0)
                if until <= now:
                    until = now + 60.0
                if float(state.get("limited_until") or 0.0) <= now:
                    _log.warning("GitHub GraphQL rate limit agotado "
                                 "(reset %s): %s",
                                 time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                               time.gmtime(until)),
                                 state["last_error"])
                state["limited_until"] = max(
                    float(state.get("limited_until") or 0.0), until)
                state["remaining"] = 0
                return None
            if allow_partial and isinstance(result.get("data"), dict):
                state["last_error"] = ""
                return result["data"]
            _log.debug("GitHub GraphQL error: %s", state["last_error"])
            return None
        state["last_error"] = ""
        data = result.get("data") if isinstance(result, dict) else None
        return data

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

    def list_commits(self, owner: str, repo: str, sha: str | None = None,
                     since: str | None = None, per_page: int = 100,
                     etag: str | None = None,
                     max_pages: int | None = 10,
                     ) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/commits — default branch unless ``sha``.

        Requires the Contents read permission on the token. Paginated like
        ``list_issues`` (ETag on the first page; ``max_pages=None`` reads all
        pages). Used only when ``[github] remote_commits`` is enabled and
        only for clone-less ``remote`` repos (E20 change 6).
        """
        path = f"/repos/{owner}/{repo}/commits"
        params: dict[str, Any] = {"per_page": per_page}
        if sha:
            params["sha"] = sha
        if since:
            params["since"] = since
        status, data, new_etag = self.rest_get(path, params, etag)
        if status != 200 or not isinstance(data, list):
            return status, data if isinstance(data, list) else None, new_etag
        all_items = list(data)
        page = 2
        while len(data) == per_page and (max_pages is None or page <= max_pages):
            page_params = dict(params)
            page_params["page"] = page
            page_status, data, _ = self.rest_get(path, page_params)
            if page_status != 200 or not isinstance(data, list) or not data:
                break
            all_items.extend(data)
            page += 1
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

    # --- Projects v2 ---

    PROJECTS_FIRST = 100
    PROJECT_FIELDS_FIRST = 100
    PROJECT_ITEM_FIELD_VALUES_FRAGMENT = """
                    __typename
                    ... on ProjectV2ItemFieldSingleSelectValue {
                      name
                      field { ... on ProjectV2SingleSelectField { name } }
                    }
                    ... on ProjectV2ItemFieldIterationValue {
                      title iterationId startDate duration
                      field { ... on ProjectV2IterationField { name } }
                    }
                    ... on ProjectV2ItemFieldDateValue {
                      date
                      field { ... on ProjectV2Field { name } }
                    }
                    ... on ProjectV2ItemFieldNumberValue {
                      number
                      field { ... on ProjectV2Field { name } }
                    }
                    ... on ProjectV2ItemFieldTextValue {
                      text
                      field { ... on ProjectV2Field { name } }
                    }
    """

    def get_repo_projects_v2(self, owner: str, repo: str) -> list[dict] | None:
        """All Projects v2 linked to a repo, paginated (100 per page).

        ``projectsV2`` was capped at ``first: 10``; a repo with more projects
        silently lost the rest. Each page asks for its own cursor. Returns
        ``None`` when a page fails or pagination cannot continue, so callers
        know the list is not complete and must not prune.
        """
        nodes_all: list[dict] = []
        after = None
        seen: set[str] = set()
        while True:
            query = f"""
            query($owner: String!, $repo: String!, $after: String) {{
              repository(owner: $owner, name: $repo) {{
                projectsV2(first: {self.PROJECTS_FIRST}, after: $after) {{
                  nodes {{ id title number }}
                  pageInfo {{ hasNextPage endCursor }}
                }}
              }}
            }}"""
            variables: dict[str, Any] = {"owner": owner, "repo": repo}
            if after:
                variables["after"] = after
            data = self.graphql(query, variables)
            if not data or not isinstance(data.get("repository"), dict):
                return None
            conn = data["repository"].get("projectsV2")
            if not isinstance(conn, dict):
                _log.warning("Projects %s/%s: respuesta sin projectsV2",
                             owner, repo)
                return None
            for node in conn.get("nodes") or []:
                if isinstance(node, dict):
                    nodes_all.append(node)
                    if node.get("id"):
                        self._project_owners[str(node["id"])] = owner
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor or cursor in seen:
                _log.warning("Projects %s/%s: hasNextPage sin cursor válido;"
                             " lectura incompleta", owner, repo)
                return None
            seen.add(cursor)
            after = cursor
        return nodes_all

    def get_owner_projects_v2(self, owner: str) -> list[dict] | None:
        """All Projects v2 owned by an organization or user, paginated.

        A project can live at ``github.com/orgs/<owner>/projects/<n>`` or
        ``github.com/users/<owner>/projects/<n>`` without being linked to any
        repository (``repository.projectsV2`` misses it). Both holders are
        asked in the same query; GraphQL answers an error for the half that
        does not exist (an org login on ``user`` or vice versa), so
        ``allow_partial`` keeps the valid half. Returns ``None`` when a page
        fails or pagination cannot continue, so callers keep the previous
        boards; an owner with no such project returns ``[]``.
        """
        query = f"""
        query($login: String!, $after: String) {{
          organization(login: $login) {{
            projectsV2(first: {self.PROJECTS_FIRST}, after: $after) {{
              nodes {{ id title number }}
              pageInfo {{ hasNextPage endCursor }}
            }}
          }}
          user(login: $login) {{
            projectsV2(first: {self.PROJECTS_FIRST}, after: $after) {{
              nodes {{ id title number }}
              pageInfo {{ hasNextPage endCursor }}
            }}
          }}
        }}"""
        nodes_all: list[dict] = []
        after = None
        seen: set[str] = set()
        holder_kind: str | None = None
        while True:
            variables: dict[str, Any] = {"login": owner}
            if after:
                variables["after"] = after
            data = self.graphql(query, variables, allow_partial=True,
                                owner=owner)
            if not isinstance(data, dict):
                return None
            holder = None
            for kind in ("organization", "user"):
                candidate = data.get(kind)
                if not isinstance(candidate, dict):
                    continue
                conn = candidate.get("projectsV2")
                if isinstance(conn, dict):
                    holder = conn
                    holder_kind = kind
                    break
            if holder is None:
                # A later page lost its holder: incomplete read. On the first
                # page neither owner type resolved (not an org/user or no
                # access): no projects to report.
                if holder_kind is not None:
                    return None
                return []
            for node in holder.get("nodes") or []:
                if not isinstance(node, dict) or not node.get("id"):
                    continue
                nodes_all.append(node)
                self._project_owners[str(node["id"])] = owner
            page_info = holder.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor or cursor in seen:
                _log.warning("Projects owner %s (%s): hasNextPage sin cursor"
                             " válido; lectura incompleta", owner, holder_kind)
                return None
            seen.add(cursor)
            after = cursor
        return nodes_all

    PROJECT_UPDATED_AT_CHUNK = 100

    def get_projects_updated_at(self, project_ids: list[str], owner: str | None = None
                                ) -> dict[str, str] | None:
        """Batched ``ProjectV2.updatedAt`` of several boards (cheap check).

        One GraphQL query per 100 ids with ``nodes(ids:)`` so all boards of an
        owner share a single point instead of paginating every card page.
        Returns ``{project_id: updatedAt}``; an id missing from the answer is
        absent from the dict (the caller reads that board in full). ``None``
        when a response is unusable, so the caller falls back to a full read.
        """
        ids = [str(pid) for pid in project_ids if str(pid or "").strip()]
        if not ids:
            return {}
        out: dict[str, str] = {}
        step = self.PROJECT_UPDATED_AT_CHUNK
        for start in range(0, len(ids), step):
            chunk = ids[start:start + step]
            query = """
            query($ids: [ID!]!) {
              nodes(ids: $ids) {
                ... on ProjectV2 { id updatedAt }
              }
            }"""
            data = self.graphql(query, {"ids": chunk}, owner=owner)
            if not isinstance(data, dict) or not isinstance(
                    data.get("nodes"), list):
                return None
            for node in data.get("nodes") or []:
                if not isinstance(node, dict):
                    continue
                pid = node.get("id")
                if not pid:
                    continue
                updated = node.get("updatedAt")
                if updated:
                    out[str(pid)] = str(updated)
        return out

    def get_project_by_owner_number(self, owner: str,
                                    number: int) -> dict | None:
        """Find a Project v2 by its owner (organization OR user) and number.

        The project URL is ``github.com/orgs/<owner>/projects/<number>`` or
        ``github.com/users/<owner>/projects/<number>``; project number is
        per owner, not per repo. ``allow_partial`` keeps the working half when
        the other GraphQL field (organization vs user) resolves to an error.
        Returns ``{id, title, number}`` or ``None``.
        """
        query = """
        query($login: String!, $number: Int!) {
          organization(login: $login) {
            projectV2(number: $number) { id title number }
          }
          user(login: $login) {
            projectV2(number: $number) { id title number }
          }
        }"""
        data = self.graphql(query, {"login": owner, "number": int(number)},
                            allow_partial=True)
        if not data:
            return None
        for kind in ("organization", "user"):
            holder = data.get(kind)
            if isinstance(holder, dict):
                project = holder.get("projectV2")
                if isinstance(project, dict) and project.get("id"):
                    self._project_owners[str(project["id"])] = owner
                    return project
        return None

    def _project_items_query(self) -> str:
        return f"""
        query($projectId: ID!, $after: String) {{
          node(id: $projectId) {{
            ... on ProjectV2 {{
              items(first: 100, after: $after) {{
                nodes {{
                  id
                  fieldValues(first: {self.PROJECT_FIELDS_FIRST}) {{
                    pageInfo {{ hasNextPage endCursor }}
                    nodes {{{self.PROJECT_ITEM_FIELD_VALUES_FRAGMENT}}}
                  }}
                  content {{
                    ... on Issue {{ title number state
                      repository {{ nameWithOwner }}
                      assignees(first: 5) {{ nodes {{ login }} }}
                    }}
                    ... on PullRequest {{ title number state merged
                      repository {{ nameWithOwner }}
                      assignees(first: 5) {{ nodes {{ login }} }}
                    }}
                    ... on DraftIssue {{ title id }}
                  }}
                }}
                pageInfo {{ hasNextPage endCursor }}
              }}
            }}
          }}
        }}"""

    def get_project_item_field_values(
        self, item_id: str, after: str | None = None,
        owner: str | None = None,
    ) -> tuple[list[dict] | None, str | None, bool]:
        """Next page of one item's ``fieldValues`` connection."""
        query = f"""
        query($itemId: ID!, $after: String) {{
          node(id: $itemId) {{
            ... on ProjectV2Item {{
              fieldValues(first: {self.PROJECT_FIELDS_FIRST}, after: $after) {{
                nodes {{{self.PROJECT_ITEM_FIELD_VALUES_FRAGMENT}}}
                pageInfo {{ hasNextPage endCursor }}
              }}
            }}
          }}
        }}"""
        variables: dict[str, Any] = {"itemId": item_id}
        if after:
            variables["after"] = after
        owner = owner or self._item_owners.get(str(item_id))
        data = self.graphql(query, variables, owner=owner)
        node = data.get("node") if isinstance(data, dict) else None
        if not isinstance(node, dict):
            return None, None, False
        conn = node.get("fieldValues")
        if not isinstance(conn, dict):
            _log.warning("Project item %s: respuesta sin fieldValues;"
                         " se conserva el tablero", item_id)
            return None, None, False
        page_info = conn.get("pageInfo") or {}
        return list(conn.get("nodes") or []), page_info.get("endCursor"), bool(
            page_info.get("hasNextPage"))

    def get_project_items(self, project_id: str, after: str | None = None,
                          owner: str | None = None
                          ) -> tuple[list[dict] | None, str | None, bool]:
        """Obtiene items de un Project v2 con todos sus campos y tipos.

        Paginates both the items connection (caller passes ``after``) and each
        item's ``fieldValues`` (``first: 100``; a card with more fields is
        continued with :meth:`get_project_item_field_values`). Every field
        value is parsed with its type — single select, iteration, date,
        number and text — and kept in ``fields``; ``status`` stays the card's
        ``Status`` field for existing readers. Returns
        ``(items, end_cursor, has_next_page)``.
        """
        variables: dict[str, Any] = {"projectId": project_id}
        if after:
            variables["after"] = after

        owner = owner or self._project_owners.get(str(project_id))
        data = self.graphql(self._project_items_query(), variables,
                            owner=owner)
        node = data.get("node") if isinstance(data, dict) else None
        if not isinstance(node, dict):
            if data is not None:
                _log.warning("Project %s: respuesta sin node válido;"
                             " se conserva el tablero", project_id)
            return None, None, False  # read failed: caller must not prune
        items_data = node.get("items")
        if not isinstance(items_data, dict) or (
                "nodes" not in items_data and "pageInfo" not in items_data):
            _log.warning("Project %s: respuesta sin items válida;"
                         " se conserva el tablero", project_id)
            return None, None, False

        nodes = items_data.get("nodes") or []
        page_info = items_data.get("pageInfo") or {}

        items = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            content = node.get("content") or {}
            if not content:
                continue

            fv_conn = node.get("fieldValues")
            if not isinstance(fv_conn, dict):
                _log.warning("Project %s: tarjeta sin fieldValues;"
                             " se conserva el tablero", project_id)
                return None, None, False
            raw_fields = list(fv_conn.get("nodes") or [])
            fv_page = fv_conn.get("pageInfo") or {}
            seen_cursors: set[str] = set()
            while fv_page.get("hasNextPage"):
                cursor = fv_page.get("endCursor")
                if not cursor or cursor in seen_cursors:
                    _log.warning("Project %s: fieldValues con hasNextPage"
                                 " sin cursor válido; se conserva el tablero",
                                 project_id)
                    return None, None, False
                seen_cursors.add(cursor)
                if node.get("id"):
                    self._item_owners[str(node["id"])] = owner or ""
                more, end, has_more = self.get_project_item_field_values(
                    node.get("id", ""), after=cursor, owner=owner)
                if more is None:
                    return None, None, False  # partial fields: keep the old board
                raw_fields.extend(more)
                if not has_more:
                    break
                if not end or end in seen_cursors:
                    _log.warning("Project %s: fieldValues con hasNextPage"
                                 " sin cursor nuevo; se conserva el tablero",
                                 project_id)
                    return None, None, False
                fv_page = {"endCursor": end, "hasNextPage": True}

            fields = []
            status = None
            for fv in raw_fields:
                parsed = _parse_project_field_value(fv)
                if not parsed:
                    continue
                fields.append(parsed)
                if status is None and str(parsed.get("name", "")).lower() == "status":
                    status = parsed.get("value")

            if "number" in content and "merged" in content:
                content_type = "PullRequest"
            elif "number" in content:
                content_type = "Issue"
            else:
                content_type = "DraftIssue"
            repo_obj = (content.get("repository")
                        if isinstance(content.get("repository"), dict) else {})
            content_repo = str(repo_obj.get("nameWithOwner") or "")

            items.append({
                "item_id": node["id"],
                "content_type": content_type,
                "content_number": content.get("number"),
                "content_repo": content_repo,
                "title": content.get("title", ""),
                "state": content.get("state", ""),
                "status": status,
                "assignees": [a["login"] for a in (content.get("assignees") or {}).get("nodes", [])],
                "fields": fields,
            })

        return items, page_info.get("endCursor"), page_info.get("hasNextPage", False)

    def get_project_items_lite(self, project_id: str,
                               after: str | None = None,
                               owner: str | None = None
                               ) -> tuple[list[dict] | None, str | None, bool]:
        """Lite read of a board's cards (default when board_fields is off).

        Same scope as 1.39.1: the ``Status`` field among the first 10
        ``fieldValues``, no typed fields, no ``content_repo``, 100 cards per
        page. Returns ``(items, end_cursor, has_next)``; ``(None, None,
        False)`` on a failed/invalid read so the caller keeps the old board.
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
        variables: dict[str, Any] = {"projectId": project_id}
        if after:
            variables["after"] = after
        owner = owner or self._project_owners.get(str(project_id))
        data = self.graphql(query, variables, owner=owner)
        node = data.get("node") if isinstance(data, dict) else None
        if not isinstance(node, dict):
            if data is not None:
                _log.warning("Project %s: respuesta sin node válido;"
                             " se conserva el tablero", project_id)
            return None, None, False
        items_data = node.get("items")
        if not isinstance(items_data, dict):
            _log.warning("Project %s: respuesta sin items válida;"
                         " se conserva el tablero", project_id)
            return None, None, False
        nodes = items_data.get("nodes") or []
        page_info = items_data.get("pageInfo") or {}
        items = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            content = node.get("content") or {}
            if not content:
                continue
            status = None
            for fv in (node.get("fieldValues") or {}).get("nodes") or []:
                if not isinstance(fv, dict):
                    continue
                field_info = fv.get("field") or {}
                if str(field_info.get("name") or "").lower() == "status":
                    status = fv.get("name")
                    break
            if "number" in content and "merged" in content:
                content_type = "PullRequest"
            elif "number" in content:
                content_type = "Issue"
            else:
                content_type = "DraftIssue"
            items.append({
                "item_id": node.get("id"),
                "content_type": content_type,
                "content_number": content.get("number"),
                "title": content.get("title", ""),
                "state": content.get("state", ""),
                "status": status,
                "assignees": [a["login"] for a in
                              (content.get("assignees") or {}).get("nodes", [])
                              if isinstance(a, dict) and "login" in a],
            })
        return items, page_info.get("endCursor"), bool(
            page_info.get("hasNextPage", False))

    # --- Issue comments, hierarchy and timeline ---

    ISSUE_HIERARCHY_BATCH = 25
    SUB_ISSUES_FIRST = 100
    TIMELINE_PER_PAGE = 100

    def list_issue_comments(
        self, owner: str, repo: str, since: str | None = None,
        per_page: int = 100, etag: str | None = None,
        max_pages: int | None = 10,
    ) -> tuple[int, list[dict] | None, str | None]:
        """GET /repos/{owner}/{repo}/issues/comments, paginated (ETag on page 1).

        Returns issue and PR conversation comments (GitHub mixes both).
        Pages 2..N stop once a full page reaches items older than the previous
        poll's top ``updated_at`` (sorted updated desc); ``max_pages=None``
        (backfill) still reads every page.
        """
        path = f"/repos/{owner}/{repo}/issues/comments"
        params = {"per_page": per_page, "sort": "updated", "direction": "desc"}
        if since:
            params["since"] = since
        status, data, new_etag = self.rest_get(path, params, etag)
        if status != 200 or not isinstance(data, list):
            return status, data if isinstance(data, list) else None, new_etag
        previous_top = (None if max_pages is None
                        else self._comments_latest.get((owner, repo)))

        def reached_known(items: list) -> bool:
            if not previous_top or not items:
                return False
            last = items[-1]
            updated = (str(last.get("updated_at") or "")
                       if isinstance(last, dict) else "")
            return bool(updated) and updated < previous_top

        all_items = list(data)
        page = 2
        while len(data) == per_page and (max_pages is None or page <= max_pages):
            if reached_known(data):
                break
            page_params = dict(params)
            page_params["page"] = page
            page_status, data, _ = self.rest_get(path, page_params)
            if page_status != 200 or not isinstance(data, list) or not data:
                break
            all_items.extend(data)
            page += 1
        if max_pages is not None and all_items:
            top = max((str(item.get("updated_at") or "")
                       for item in all_items if isinstance(item, dict)),
                      default="")
            if top:
                self._comments_latest[(owner, repo)] = top
        return 200, all_items, new_etag

    def get_issue_hierarchy(
        self, owner: str, repo: str, numbers: list[int],
    ) -> dict[int, dict] | None:
        """Parent and sub-issues of up to 25 issues, in one GraphQL call.

        Returns ``{number: {parent: (repo, n) | None,
        sub_issues: [(repo, n)], sub_issues_total}}``; PR numbers are absent
        (``allow_partial`` tolerates a number that is not an Issue). ``None``
        when the call failed.
        """
        nums = [int(n) for n in numbers][: self.ISSUE_HIERARCHY_BATCH]
        if not nums:
            return {}
        fields = "\n".join(
            f"""p{n}: issue(number: {n}) {{
              number
              parent {{ number repository {{ nameWithOwner }} }}
              subIssues(first: {self.SUB_ISSUES_FIRST}) {{
                totalCount
                nodes {{ number repository {{ nameWithOwner }} }}
                pageInfo {{ hasNextPage endCursor }}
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
            issue = data["repository"].get(f"p{n}")
            if not isinstance(issue, dict):
                continue
            parent = issue.get("parent")
            parent_ref = None
            if isinstance(parent, dict) and parent.get("number") is not None:
                pname = (parent.get("repository") or {}).get("nameWithOwner")
                if pname:
                    parent_ref = (pname, int(parent["number"]))
            subs: list[tuple[str, int]] = []
            sub_conn = issue.get("subIssues") or {}
            for node in sub_conn.get("nodes") or []:
                if not isinstance(node, dict) or node.get("number") is None:
                    continue
                sname = (node.get("repository") or {}).get("nameWithOwner")
                if sname:
                    subs.append((sname, int(node["number"])))
            total = int(sub_conn.get("totalCount") or len(subs))
            page_info = sub_conn.get("pageInfo") or {}
            seen_cursors: set[str] = set()
            while page_info.get("hasNextPage"):
                cursor = page_info.get("endCursor")
                if not cursor or cursor in seen_cursors:
                    _log.warning("Issue hierarchy %s/%s#%s: subIssues con"
                                 " hasNextPage sin cursor válido", owner,
                                 repo, n)
                    return None
                seen_cursors.add(cursor)
                more_conn = self._get_sub_issues_page(owner, repo, n, cursor)
                if more_conn is None:
                    return None
                for node in more_conn.get("nodes") or []:
                    if not isinstance(node, dict) or node.get("number") is None:
                        continue
                    sname = (node.get("repository") or {}).get("nameWithOwner")
                    if sname:
                        subs.append((sname, int(node["number"])))
                total = max(total, int(more_conn.get("totalCount") or 0))
                page_info = more_conn.get("pageInfo") or {}
            out[n] = {
                "parent": parent_ref,
                "sub_issues": subs,
                "sub_issues_total": max(total, len(subs)),
            }
        return out

    def _get_sub_issues_page(
        self, owner: str, repo: str, number: int, after: str,
    ) -> dict | None:
        """Next ``subIssues`` page of one issue; None on a failed read."""
        query = f"""
        query($owner: String!, $repo: String!, $number: Int!, $after: String) {{
          repository(owner: $owner, name: $repo) {{
            issue(number: $number) {{
              subIssues(first: {self.SUB_ISSUES_FIRST}, after: $after) {{
                totalCount
                nodes {{ number repository {{ nameWithOwner }} }}
                pageInfo {{ hasNextPage endCursor }}
              }}
            }}
          }}
        }}"""
        data = self.graphql(
            query, {"owner": owner, "repo": repo, "number": int(number),
                    "after": after}, allow_partial=True)
        if not data or not isinstance(data.get("repository"), dict):
            return None
        issue = data["repository"].get("issue")
        if not isinstance(issue, dict):
            return None
        conn = issue.get("subIssues")
        if not isinstance(conn, dict):
            return None
        return conn

    PROJECT_STATUS_TIMELINE_FIRST = 100

    def get_issue_status_history(
        self, owner: str, repo: str, number: int,
        max_pages: int | None = 10,
    ) -> list[dict] | None:
        """Project Status changes from the issue/PR GraphQL timeline.

        Reads ``ProjectV2ItemStatusChangedEvent`` on ``timelineItems`` of the
        issue **or** pull request (one number belongs to one of them; a null
        content field is not an error). Each event carries ``id``,
        ``createdAt``, ``actor { login }``, ``previousStatus``, ``status``
        and ``project { id title }``. Paginated with ``pageInfo``/``after``;
        ``max_pages=None`` reads every page (backfill), the bounded default
        is the poll. Returns ``None`` when a page fails or a cursor is missing
        or repeated, so the caller can retry; an empty timeline returns [].
        """
        query = f"""
        query($owner: String!, $repo: String!, $number: Int!,
              $after: String) {{
          repository(owner: $owner, name: $repo) {{
            issue(number: $number) {{
              timelineItems(first: {self.PROJECT_STATUS_TIMELINE_FIRST},
                            after: $after,
                            itemTypes: [PROJECT_V2_ITEM_STATUS_CHANGED_EVENT]) {{
                nodes {{
                  __typename
                  ... on ProjectV2ItemStatusChangedEvent {{
                    id createdAt previousStatus status
                    actor {{ login }}
                    project {{ id title }}
                  }}
                }}
                pageInfo {{ hasNextPage endCursor }}
              }}
            }}
            pullRequest(number: $number) {{
              timelineItems(first: {self.PROJECT_STATUS_TIMELINE_FIRST},
                            after: $after,
                            itemTypes: [PROJECT_V2_ITEM_STATUS_CHANGED_EVENT]) {{
                nodes {{
                  __typename
                  ... on ProjectV2ItemStatusChangedEvent {{
                    id createdAt previousStatus status
                    actor {{ login }}
                    project {{ id title }}
                  }}
                }}
                pageInfo {{ hasNextPage endCursor }}
              }}
            }}
          }}
        }}"""
        events: list[dict] = []
        after = None
        seen: set[str] = set()
        pages = 0
        while True:
            variables: dict[str, Any] = {
                "owner": owner, "repo": repo, "number": int(number)}
            if after:
                variables["after"] = after
            data = self.graphql(query, variables, allow_partial=True,
                                owner=owner)
            if not isinstance(data, dict):
                return None
            repository = data.get("repository")
            if not isinstance(repository, dict):
                return None
            conn = None
            for kind in ("issue", "pullRequest"):
                holder = repository.get(kind)
                if not isinstance(holder, dict):
                    continue
                candidate = holder.get("timelineItems")
                if isinstance(candidate, dict):
                    conn = candidate
                    break
            if conn is None:
                # The number exists in neither connection (deleted or not a
                # number GitHub returns): empty history, not a failed read.
                return events
            nodes = conn.get("nodes")
            if nodes is not None and not isinstance(nodes, list):
                return None
            events.extend(n for n in (nodes or []) if isinstance(n, dict))
            pages += 1
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            if max_pages is not None and pages >= max_pages:
                break
            cursor = page_info.get("endCursor")
            if not cursor or cursor in seen:
                _log.warning("Issue status history %s/%s#%s: hasNextPage sin"
                             " cursor válido; lectura incompleta", owner,
                             repo, number)
                return None
            seen.add(cursor)
            after = cursor
        return events

    def list_issue_timeline(
        self, owner: str, repo: str, number: int,
        max_pages: int | None = 10, per_page: int = 100,
    ) -> tuple[int, list[dict] | None]:
        """GET /repos/{owner}/{repo}/issues/{number}/timeline, paginated.

        ``max_pages=None`` reads every page (backfill); the poll uses the
        bounded default. Returns ``(status, events)``; on a failed page the
        events are not returned (``None``) so the caller retries later.
        """
        path = f"/repos/{owner}/{repo}/issues/{int(number)}/timeline"
        all_items: list[dict] = []
        page = 1
        while True:
            url = (f"{self.BASE_URL}{path}?"
                   + urllib.parse.urlencode({"per_page": per_page, "page": page}))
            status, _headers, body = self._request(
                "GET", url, headers={"Accept": "application/vnd.github+json"},
                token=self.token_for_owner(owner))
            if status != 200:
                return status if status else 0, None
            try:
                data = json.loads(body) if body else []
            except json.JSONDecodeError:
                return 0, None
            if not isinstance(data, list):
                return 0, None
            all_items.extend(x for x in data if isinstance(x, dict))
            if len(data) < per_page:
                break
            if max_pages is not None and page >= max_pages:
                break
            page += 1
        return 200, all_items

    @property
    def rate_remaining(self) -> int:
        return self._rate_remaining
