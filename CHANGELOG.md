# Changelog

All notable changes to MoolMesh are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/). Versions follow [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

---

## [1.44.0] — 2026-12-31

### Added
- **Cloud-provider fields for `[[tmux.llm_servers]]`** — optional `headers = { … }` (fixed extra HTTP headers; auth-looking names such as `Authorization`, `Cookie` or anything with `key`/`token`/`secret`/`auth`/`passw`/`passcode`/`passphrase`/`bearer`/`signature`/`csrf`/`xsrf`/`session` or a `sig`/`pass`/`jwt`/`private` name segment, reserved names and values outside visible ASCII, space and tab are dropped with a warning — the key still comes only from `key_env`/`key_file`/`key_var`), `session_header` + `session_prefix` (a stable per-conversation id for providers that route or cache by conversation: `prefix` + 32 hex characters of a salted SHA-256 of the window, for the window summary, or of the pane, for the per-pane phrase; the salt is created once in `~/.moolmesh/llm-session-salt` with permissions 0600, published atomically (an empty or malformed file is regenerated; an unwritable directory falls back to an in-memory salt with one warning) and never logged, and no host, session, window or pane name is ever sent) and `thinking_kwargs` (`true`/`false` forces or suppresses `chat_template_kwargs`). Example in `docs/TMUX.md` for a cloud server that requires `x-opencode-session`. `[[llm.servers]]` (digests, `qwen_local`) accepts `headers` and `thinking_kwargs` too; `session_header` there is ignored with a warning (tmux only).
- **Readable LLM server errors** (tmux and digests) — a non-200 reply now sets `last_error` to `HTTP <code>` plus the code and message (cut at 100 characters) of a JSON error body, e.g. `HTTP 429 rate limit` or `HTTP 403 ip_not_allowed (IP no permitida)`; plain-text bodies are never echoed and the key/`Bearer` values are masked. In tmux, a 429/503 with `Retry-After` puts that server on hold (capped at 900 s) and requests fail over to the next one; still one attempt per server and request, no retry loop.

### Changed
- **`chat_template_kwargs` only for local servers by default** — the tmux client used to send `chat_template_kwargs: {"enable_thinking": false}` (a vLLM field) to every server; cloud servers now do not receive it unless `thinking_kwargs = true`. Local/tailnet servers (and `local = true`) keep receiving it. A reasoning model that returns an empty `content` with only `reasoning_content` still counts as an invalid reply and fails over.

### Fixed
- **`config.toml` no longer becomes unreadable after saving a value with a control character** — `save_config` now escapes every control character (and DEL) as `\uXXXX`, so e.g. a `model` containing `\u0007` survives the reload (it used to be written raw and the next load failed).

### Upgrade notes
- Cloud servers in `[[tmux.llm_servers]]` no longer receive `chat_template_kwargs` by default. If a cloud endpoint you use runs vLLM and needs it to disable thinking, add `thinking_kwargs = true` to that server. Local configurations are unchanged.

---

## [1.43.0] — 2026-12-29

### Added
- **`role_label` on `/api/tmux`** — each pane now carries its optional tmux `@rol` label as `role_label` (masked and redacted like the other visible texts, never sent to the LLM and never stored in `tmux.db`), shown as a sober chip on the `/tmux` pane card and popover; the collector accepts 21/20/19/17/15-field `list-panes` rows with safe defaults for the older formats.
- **Window summary v2** — `summaries` gains additive columns (`bullets_json`, `full_text`, `pane_ids_json`, `revision`) and the `/api/tmux` window exposes `summary_bullets` (up to 4, 160 characters each, one per relevant pane, headed by its `role_label`), `summary_full` (up to 400 characters), `summary_updated_at` (snapshot time), `summary_revision`, `summary_pane_ids`, `summary_error`, `summary_pending` and deterministic `highlights` recomputed on every read. The summary comes from one JSON LLM call with a deterministic fallback, regenerates on real phrase/detail/light changes with a per-window debounce (`summary_debounce_s`) and global caps (`summary_max_concurrent`, `summary_max_per_minute`) in background threads, masks, redacts and word-cuts every text again after masking, and on LLM failure keeps the last good summary with one automatic retry. The summary prompt states facts from the pane phrases only and forbids speculating (no "lo que sugiere", "probablemente", "parece que"), like the Daily.
- **`mool tmux privacy-check [--json]` and `[tmux] privacy_match`** — `privacy-check` prints the active privacy mode and match mode, total and private pane counts and how many panes each configured term hides, never paths, names, titles or commands; `privacy_match` selects `substring` (default, unchanged) or `segment` (the term must equal a whole `/`-separated path segment; trimmed and lowercased), applied to the `/tmux` view, the `mool tmux status` one-shot sweep and the MCP overview.

### Changed
- **Portfolio identity fixes without configuration** — a stale `git_root` folds into the `git_remote` of the same exact path when the evidence is unambiguous (a path claimed by two remotes is never folded), a `path_hash` row whose directory is gone resolves through the identity memory, worktrees count toward their repo, OS system roots (`/etc`, `/usr`, `/var`, `/bin`, `/sbin`) are never projects for `path_hash`/`git_root` anchors (a `git_remote` checkout under `/var` or `/usr` keeps its repo), and `reference_containers` also applies inside the harness collapse. Classification stays read-layer; `FOLD_STALE_GIT_ROOTS = False` turns the fixes off. The Portfolio can therefore show fewer project rows (duplicate keys folded into one); totals are unchanged.
- **`summary` is cut by word** — the 120-character `summary` never ends mid-word (also after masking), and the v2 bullet and full texts are word-cut again after masking.
- **`mool tmux status` one-shot sweep respects `privacy = own/off`** — when `tmux.db` is missing or empty, the sweep now uses the view's privacy list (`view_privacy_terms`) and `privacy_match` instead of always applying the shared denylist.

### Fixed
- **`summary_pending` no longer sticks on `/api/tmux`** — it comes from the service's dirty/in-flight/failed state, so a pane phrase regenerated with the same text and detail does not leave the window pending; `summary_updated_at` records the snapshot time, not the end of the LLM call.

### Upgrade notes
- `mool daemon restart` (and `mool tmux serve` if you use it) applies the additive migration of the `summaries` table in `tmux.db` (`bullets_json`, `full_text`, `pane_ids_json`, `revision`); existing rows are kept and 1.42 can still read the migrated database.
- `/api/tmux` only adds optional window fields (`summary_updated_at`, `summary_revision`, `summary_pane_ids`, `summary_bullets`, `summary_full`, `summary_pending`, `summary_error`, `highlights`) and pane `role_label`; `version` stays `1` and a validator written against the previous schema still accepts the document.
- The Portfolio may show fewer projects because duplicate keys are folded into one; the totals (sessions, active days, touches and outcomes) do not change.
- With `privacy = own` or `off`, `mool tmux status` in its one-shot sweep (no stored snapshot) now hides what the view hides instead of always applying the shared denylist.
- New `[tmux]` options and defaults: `privacy_match = "substring"` (`SEGMENT` and ` segment ` are accepted as `segment`), `summary_debounce_s = 15.0`, `summary_max_concurrent = 2`, `summary_max_per_minute = 12`. Defaults are omitted from `config.toml`.

---

## [1.42.0] — 2026-12-29

### Added
- **Digest export (`mool digest export`)** — `mool digest export --since S [--until U] [--period daily|weekly] [--repo R] --dir DIR [--min-level 3]` exports the digests already stored in `daily_digests` as `DIR/<repo-slug>/<period>-<date>.md` and `.json` (schema `moolmesh.digest.v1`, described in `docs/DIGEST-EXPORT.md` / `docs/DIGEST-EXPORT.es.md` and `docs/schema/digest.v1.schema.json`). It is read-only over `github.db` and **never calls an LLM** or generates digests. `--since`/`--until` accept the digest-backfill formats (`Nd`, `Nw`, `YYYY-MM-DD`; default end yesterday; weekly covers complete Monday–Sunday weeks), `--repo` reuses the repo selector, and each period exports the highest stored level meeting `--min-level` (default 3). The JSON carries `repo`, `period`, `date`/`week_start`, `level`, `narrative` (L3 if present, else L2 text), `figures` from L1 stats (commits, lines, authors, PRs, issues), `generated_at`, `exported_at` and `moolmesh_version`; the `.md` has the same key fields as YAML front matter followed by the narrative. With `hide_project_names`, the repo, the directory slug and owner/repo occurrences inside the narrative (branches, paths, titles, authors) are masked via `masked_label` / `mask_repo_text`, including digests stored with real names; `figures` carries only the L1 counts. Writes are atomic (`.tmp`, `fsync`, `os.replace`), idempotent by content hash (identical content keeps files and mtimes; an L3 replaces an older L2 export), create new directories `0700` and files `0600`, never include absolute paths or host data, and the final report counts written, unchanged and skipped-by-level entries.

---

## [1.41.0] — 2026-12-27

### Added
- **Local digest LLM provider (`qwen_local`) and digest backfill** — `[llm] provider = "qwen_local"` with ordered `[[llm.servers]]` entries (`name`, `url`, `model`, `key_file`/`key_var`/`key_env`, optional `timeout`, `max_concurrent`, `local`) tries servers in order with failover **only** on a network error/000, HTTP 502, HTTP 503 or a server timeout (120 s default); any other response (400/401/500, invalid JSON) fails that operation without trying another server, and if every server fails the request fails without falling back to another provider. It validates every server URL as local (localhost, private network or tailnet; even `local = true` cannot bypass it), caps concurrency per server with `BoundedSemaphore` (`max_concurrent`, 3 by default), sends `stream = false`, low temperature and `chat_template_kwargs = {"enable_thinking": false}`, and exposes `last_server`/`last_error`/`status()` plus `LocalLLMError.server|last_error|attempts` without ever logging or returning keys. `create_llm_client`/`build_llm_client(config)` wire the provider for the dashboard and CLI; the `ollama`/OpenAI-compatible single-endpoint paths are unchanged. New `mool digest backfill --since 60d|Nw|YYYY-MM-DD [--repo R] [--period daily|weekly] [--dry-run] [--max-concurrent N]` requires `provider = "qwen_local"` (clear error otherwise, never switches provider mid-run), resolves ranges ending yesterday (local day), backfills only complete Monday-Sunday weeks for `--period weekly`, skips periods without activity (`skipped_empty`) and periods that already have L3, attempts existing L2 rows directly without serving them from the L2 cache, writes each L3 immediately (idempotent and resumable after a cut), caps requests per server with `--max-concurrent` (default 1; with the daemon running its own 3-per-server semaphore applies, so keep the combined total <= 3 per server or run it with the daemon stopped), prints `[i/N] repo date period → L3 ok (server, seconds) | fallo (reason) | skip` lines plus a final summary (ok, failures, skipped, average seconds per digest, total time) with repo labels masked by `masked_label` when `hide_project_names` is active, and supports `--dry-run` (lists the plan and estimates time without LLM calls or writes).
- **Digest prompts: Spanish, anti-invention, continuity and privacy** — daily and weekly system prompts are in Spanish and explicitly forbid inventing (every claim must be justified by the prompt data); they name the real PRs and issues with number and title from the stats (daily closed issues now include titles, stale issues include title and age, PR authors are included; weekly includes opened/merged PRs and closed/opened issue titles). Removed asks for data that is not supplied (review speed, open-all-week issues, unconditional week-over-week trends); the weekly prompt now receives a short previous-week context — its cached L3 if it exists, otherwise its L2 figures — and asks what continued and what changed without inventing. Prompt privacy: with `hide_project_names = true`, every provider gets the repo masked with `masked_label` and owner/repo occurrences masked inside branches, paths, authors and titles; with it off, real names go only to `qwen_local` (validated local), while `ollama`/external OpenAI-compatible providers get the same masked prompt as with hide on.
- **Digest prompts do not speculate** — daily and weekly system prompts now state facts from the prompt data only, forbid speculating about causes, motives or intentions, ban hedging words (`probablemente`, `sugiere`, `posiblemente`, `parece`, `podría deberse`) and ask for observable facts (pending/open issues, most-touched files) instead of explanations, implications or prioritization.

### Fixed
- **`force_refresh` no longer downgrades a cached L3 when the LLM fails** — `DigestEngine` reads the existing L3 row before calling the LLM and never deletes it in advance: a successful regeneration replaces it, a failed regeneration preserves and returns the previous L3 (and does not update L2 when an L3 existed), and L2 is updated only when there was no previous L3. `LocalLLMError` from the local client is treated as an LLM failure with the same L2 fallback.
- **Digest prompt masking missed identifiers joined by `_`** — `mask_repo_text` now treats `_` as a separator and uses Unicode letter/digit token boundaries, so branches, paths, titles, authors and the previous-week context such as `feature/acme_widget`, `ACME_bot`, `src/widget_helper.py`, `acme_widget docs` and a repo like `my_widget` inside `my_widget_services` are masked with `hide_project_names` and for external providers; camelCase concatenations without a separator (`acmeWidget`, `WidgetHelper`) remain a documented limitation.

---

## [1.40.1] — 2026-12-26

### Fixed
- **Projects lite read spends ~1 point per cycle on unchanged boards** — the batched `ProjectV2.updatedAt` skip (`GitHubClient.get_projects_updated_at`) and the periodic safety full read (`[github] project_full_refresh_minutes`, 30 minutes by default) now apply to the default lite read (`board_fields = false`) too, not only with `board_fields = true`. With the default config an unchanged board is skipped: only the ~1-point batched `updatedAt` check runs (plus the repo lists when their cache expires) and 0 card pages are read. A newly linked repo, read failures, a missing `project_updated_at` baseline, an expired refresh or a changed `updatedAt` read the board, and a failed `updatedAt` check falls back to reading it as before. `project_updated_at` and `last_read_ok_at` are stored by the lite read too (migration 14, already present); the lite mode adds nothing else (no owner-level boards, typed fields, pruning or diffs).

---

## [1.40.0] — 2026-12-26

GitHub coordination data for the sentinel work: complete Projects v2 boards,
references extracted before the body is truncated, and status history from the
timeline — MoolMesh can now serve as a local, read-only **coordination data
source** for external consumers through the `coordination.v1` 1.1 contract,
`mool activity export` (`activity.v1` 1.1) and the read-only MCP tools. All
coordination options that spend extra GitHub quota or disk are **off by
default** (criterion B: a default OSS config asks for the same or fewer GitHub
requests than 1.39.1). Additive only: github.db migration 9 adds one nullable column and
five tables, migration 10 adds the per-element hierarchy sync marker table
plus a `status` column on the timeline sync table, migration 11 adds
`gone_reason`/`gone_at` on the timeline sync table and `reason` on the
hierarchy marker, and migration 12 adds `content_repo` to board cards,
`project_id`/`source` to issue events and `status_fetched_at` to the timeline
sync table, migration 13 adds board read-failure state (`read_failures`,
`last_read_error`, `last_failure_at`, `last_read_ok_at`) to `github_projects`
and migration 14 adds `project_updated_at` to `github_projects`; no existing
column or row changes, and `mool snapshot export` still produces
the same bytes for the same data.

### Added
- **Coordination data as an opt-in data source (default off)** — `[github] board_fields = false`, `[github] status_history = false` and `[github] references = false` gate every new coordination feature that spends quota or disk; `[github] remote_commits` stays off too. With the defaults the daemon keeps the 1.39.1 Projects lite read (repo-linked boards only, `Status` among the first 10 `fieldValues`, no typed fields/`content_repo`), requests no comments, hierarchy, timeline or GraphQL status history and writes no references, events or markers; the repo-linked project list cache (10 min) and per-cycle board dedupe remain active, so one default cycle asks for the same or fewer GitHub requests than 1.39.1 (covered by a counting test). A user who wants the full dataset for a sentinel enables the three options (`board_fields = true`, `references = true`, `status_history = true`); each option, its default and its cost are documented in [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md) §Configuration and in the README (EN/ES).
- **Full Projects v2 boards (opt-in: `[github] board_fields = true`)** — `projectsV2` and each card's `fieldValues` are paginated (100 per page instead of the old `first: 10`), and every field value is stored with its type: single select, iteration, date, number and text (`github_project_item_fields`, with dates also in `date_value`). Cards removed from a board are pruned on the next read without touching status history. Projects are stored in `github_projects` and can be found by owner (organization or user) and number (`GitHubClient.get_project_by_owner_number`, `GitStore.find_project_by_owner_number`). Owner-level boards not linked to any repo are discovered with `organization.projectsV2`/`user.projectsV2` (`GitHubClient.get_owner_projects_v2`) and attached to the owner's home repo, polling their cards once per cycle. Each card stores the repository of its content (`content_repo`) from GraphQL; `github_project_items` gains a nullable `project_id`; the existing dashboard/MCP board shape is unchanged.
- **References extracted before truncating the body (opt-in: `[github] references = true`)** — `#n`, `owner/repo#n`, issue/PR URLs, closing keywords (`close`/`closes`/`closed`, `fix`/`fixes`/`fixed`, `resolve`/`resolves`/`resolved`), configurable external codes (`[github] reference_patterns = ["TKT#\\d+", "ACME-\\d+"]`) and parent/sub-issue links from the API (not text) are stored in `github_references` with type and source (title, body, comment, api). The cached `github_issues.body` remains truncated to 500 characters. Comments are polled with an ETag; `repo sync --all` backfills references for every issue and comment only when `references = true`. With the option off no references, comments or hierarchy are requested or stored. Contract: [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md) (`docs/COORDINATION.es.md`), contract `coordination.v1` 1.1.
- **Status history from timeline, GraphQL and board diffs (opt-in: `[github] status_history = true`)** — closed/reopened from the REST timeline, exact `Status` changes from GraphQL `ProjectV2ItemStatusChangedEvent` while GitHub records them, and poll diffs of `single_select`/`iteration` fields (`source = diff`, poll time, no actor) are stored in `github_issue_events`; with `status_history = false` no timeline/GraphQL status read or diff is made and `mool repo backfill-issue-events` stays a manual command that never runs by itself. Each event stores `project_id`, `source` (`timeline`/`graphql`/`diff`), previous/new value, actor and date, plus `github_issue_event_sync` (`status_fetched_at` for the GraphQL status read); duplicate transitions are deduplicated and diff events are attributed to the card's `content_repo`; `INSERT OR IGNORE` on a stable event id makes re-reads idempotent. New command `mool repo backfill-issue-events [PATH | --all-registered] [--missing | --all] [--limit N] [--pause SECONDS]`: `--missing` (default) asks pending elements with Projects movement first, `--all` re-reads every cached element least-recently-read first, `--limit` caps elements per run and `--pause` paces API calls; paginated, resumable (also retries elements whose REST timeline was already marked before migration 12), exits non-zero when an element fails. The normal harvest reads elements with a Projects poll-diff event before the rest (even on a `304`), because moving a card does not change the issue's `updated_at`.
- **Official container mode** — root `Dockerfile` + `.dockerignore` (`python:3.12-slim`, non-root user, `HOME=/data` volume, `EXPOSE 5200` as documentation only, `HEALTHCHECK` against `/health`, foreground `mool daemon start --host 0.0.0.0 --port 5200`). `hub/daemon.py` detects containers without `INVOCATION_ID` (`/.dockerenv`, `/run/.containerenv`, `container=`, or `MOOLMESH_FOREGROUND=1`) so `docker stop` is a clean SIGTERM exit; `/health` stays `healthy` without local agent folders and `[daemon] github_only` / `MOOLMESH_GITHUB_ONLY=1` skips local watchers explicitly. Secrets read from files: `GITHUB_TOKEN_FILE`, `*_FILE` companions for LLM/provider/tmux keys, and `file:`/`env:` config values, never logged. Docs: [`docs/CONTAINER.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/CONTAINER.md) / `docs/CONTAINER.es.md`.
- **One GitHub token per owner** — `[github.tokens]` in `config.toml` maps an organization or user to `file:PATH`, `env:VAR` or a literal; `GitHubClient` chooses the token by repo owner in REST paths, GraphQL variables and remembered Projects v2 ids, falling back to the single global token. `mool doctor` lists the owner names that have a token, never a value.
- **Versioned activity export** — `mool activity export --since --until [--repo ...] [--reference-sources title,body,comment,api] [--output FILE] [--allow-incomplete]` (schema `activity.v1`, contract `1.1`): deterministic JSON with elements (issues/PRs: state, dates, author, labels, milestone, PR stats/closes), every card of the exported boards with typed fields, `content_repo` and unique document-wide by `(project_id, item_id)` (cross-repo cards included), extracted references (optionally filtered by origin), and status history with `project_id`/`project`/`source` provenance (timeline, GraphQL, poll diff), per repo with freshness. Events also carry the optional stable cross-source `event_key` (`k:<sha1>` of the canonical fields) without changing source-specific `event_id`; `freshness.boards` reports failed board reads with a note and failure counts without marking the repo incomplete. `1.1` only adds optional fields/behaviour on top of `1.0`; read-only over `github.db`, no API calls; `snapshot.v1` is unchanged. With `hide_project_names` active, `mool activity export` masks visible repo/org/board/close-target labels like the MCP tool (labels only; free text and person fields are not masked). Contract: [`docs/schema/activity.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/activity.v1.md) / `activity.v1.es.md`.
- **GitHub-only rows in the production view (E20 change 9)** — `get_portfolio_production` (MCP and `/api/workspace/portfolio/production`) now includes every followed repo with cached GitHub issues/PRs even when it has no local agent sessions (including `github_only` containers where `workspace.db` has no sessions or does not exist): effort `0`, real all-time and window outcome, and the explicit mark `sessions_measurable: false` / `sessions_basis: "no_local_sessions"` — never a silent zero. Rows for projects with local sessions keep their exact previous shape. With `[team] per_contributor = true` these rows carry the same per-contributor breakdown. Privacy guard: with `hide_project_names` active no new GitHub-only row is added — the production view returns exactly the 1.39.1 rows (remote-only repos with activity in the window, labels masked, legacy shape without the change-9 marks) and omits the change-9 rows; a read no longer migrates an empty `workspace.db`.
- **Local read-only MCP tools for coordination data** — stdio-only tools over the E19/E20 tables: `get_github_projects` (Projects v2 boards, typed fields per card and `content_repo`), `get_github_references` (source/destination filters), `get_github_issue_events` (by repo, issue and local-day range, with `project_id`/`source`) and `get_activity` (the same `activity.v1` document as `mool activity export` with the same filters, including `reference_sources`). The three table tools are paginated (`limit` 1–500 / `offset`), `get_activity` returns the full `activity.v1` document, all four are wrapped with `stale_server` / `freshness`, honor `hide_project_names`, never surface excluded repos, and return empty results with a `reason` on a missing/unmigrated database or no data — without raising.
- **Commits of clone-less repos (opt-in)** — `[github] remote_commits = true` (off by default) reads the default branch through `GET /repos/{owner}/{repo}/commits` for `kind = "remote"` repos (needs Contents read) and stores them in the existing `git_commits` table idempotently; cloned repos are never fetched this way, so nothing is duplicated.
- **No-harvest daemon mode** — `mool dashboard --no-harvest`, `mool daemon start --no-harvest` / `restart --no-harvest`, `MOOLMESH_NO_HARVEST=1` (wins over config) or `[daemon] no_harvest = true` starts no provider watchers, Git/GitHub harvesters, workspace observer/attributor or tmux collection; the HTTP server still serves every screen and API from the existing databases and `/health` reports `"mode": "no-harvest"` (`"harvest"` otherwise). For test/preview daemons on other ports sharing a token without spending GitHub quota.

### Fixed
- **Project Pulse counts PRs as issues** — `GET /api/github/issues` now filters `is_pull_request = 0` (`GitStore.get_issues(..., issues_only=True)`), so open PRs are no longer listed or counted as open issues.
- **“Last N hours” window in MCP and CLI** — `get_active_sessions`, `get_sessions`, `mool sessions --hours`, `mool query sessions --hours` and `EventStore.get_sessions` now compare real UTC instants (`now - hours`) against timestamps stored as `Z`, `+00:00` or with a space, instead of comparing the ISO text lexicographically against `datetime('now', …)`.
- **Code Timeline `Hoy ↻` loaded yesterday** — the button now sets the selected date to today (the default on load stays yesterday, the last complete day), so the digest and inputs both show today.
- **`mool status` and `mool doctor` used the wrong port and mixed PIDs** — the daemon records its real host/port next to the pidfile (`daemon.endpoint.json`); both commands probe that port (including `--port` non-default) and check that `/health.pid` matches the pidfile before reporting the daemon's events/status.
- **REST quota budget (v1.39.0 bug, ~4,200 requests/hour per 53-repo daemon)** — the milestones poll ran unconditionally every 60 s without an ETag (53 repos → 3,180 charged requests/hour, 76% of the measured ~70/min). `GET /repos/{owner}/{repo}/milestones` now sends `If-None-Match` and an unchanged repo is a free `304`; a changed issues or comment poll stops paging at the first page boundary older than the previous top `updated_at` instead of re-reading up to 10 pages (13 repos with >100 items produced 57 extra pages per wave); issues/PRs now default to 60 s (`[github] issues_interval_seconds`, was 15 s) and milestones to 60 s (`[github] milestones_interval_seconds`). ETags are in memory per repo (a restart costs one charged `200` per repo plus one bounded issues/comments read, then `304` again; documented in §7). `[github] min_remaining` (default `0`, today's behavior) makes the REST client pause until `x-ratelimit-reset` when `x-ratelimit-remaining` drops below it (once per window, never logging a token; GraphQL is a separate quota). Deterministic charged cost after the fix: 0/h (conditional requests are `304`); only changes spend, well under the 1,000 REST/h target. The recurring `orgs/*` cost is 0 (only `mool repo add --owner` lists `orgs/{owner}/repos`). Full per-endpoint account in `docs/COORDINATION.md` §7 / `docs/COORDINATION.es.md` §7.
- **GraphQL quota guard and board-failure freshness** — with many registered repos the per-minute repo-projects queries plus the paginated card reads (2 points per page of up to 100 cards; a project linked to several repos is read once per linked repo) could consume more than the 5,000 points/hour GraphQL limit, so board reads failed near the end of a window with a `RATE_LIMIT` error that was silently swallowed. `GitHubClient.graphql` now detects `RATE_LIMIT`/`remaining: 0` per token, remembers the reset time, stops issuing requests until then and exposes the reason (`graphql_blocked_seconds`/`graphql_remaining`/`graphql_last_error`, never logging a token); the projects loop waits for the reset instead of retrying every board every cycle; repo-linked and owner-level project lists are cached for 10 minutes (`REPO_PROJECTS_TTL`/`OWNER_PROJECTS_TTL`; failures retry after 60 s), each board's cards are read once per cycle across all linked repos (stored under each linked repo, diff events only from the home copy), with `board_fields = true` unchanged boards are skipped by a batched 1-point `ProjectV2.updatedAt` check (`GitHubClient.get_projects_updated_at`, verified read-only against GitHub: card moves (Status edits) advance `updatedAt`; other field edits are covered by the 30-minute full read), and every board is fully read every 30 minutes (`[github] project_full_refresh_minutes`, 0 disables it); the poll cadence is `[github] project_interval_seconds` (default 60) and migration 14 stores the baseline (`project_updated_at`). Scenario of 50 repos and 22 boards: ~7,200 points/hour before (~2,300–2,700 at the measured ~17 sweeps/hour) → **~586–610 points/hour after** (49 card-page calls per full refresh: 48 unique card pages plus an empty board; 220/h worst-case with 55), under the 800 target with margin for changed boards. Each failed board read increments consecutive failures and stores the reason/date (`github_projects`, migration 13) while keeping the previous cards; a complete read clears it. `activity.v1` surfaces this in `freshness.boards` and a note without marking the repo incomplete.
- **Board reads fail safe** — a `null` or empty project `node`, a project list page or items/`fieldValues` page with `hasNextPage: true` and a missing or repeated cursor are now failed reads: the previous board is kept and the failure is logged instead of pruning cards or accepting partial fields. Legacy cards with `project_id IS NULL` are pruned only after a complete, successful read of every project of the repo.
- **Hierarchy backlog drains over polls** — `github_issue_hierarchy_sync` (migration 10) marks each issue's `updated_at` only after its parent/sub-issue links were read successfully, so issues beyond the 50-per-poll cap — including those cached before the upgrade — are processed in the following polls even on a `304`; `subIssues` now paginates past 100 with `pageInfo`/`after`.
- **Issues GitHub does not return no longer take the hierarchy cap** — an issue absent from `get_issue_hierarchy` (deleted or converted to a PR) is marked processed with reason `not_found` (migration 11) at its current `updated_at`, so it leaves `list_issues_missing_hierarchy` instead of consuming the 50-per-poll cap on every poll; a failed batch is still not marked.
- **Repo access is checked before marking elements `gone`** — before a 404/410 marks an element gone, `mool repo backfill-issue-events` makes one `GET /repos/{owner}/{repo}` per repo. A 403/404 there leaves everything pending, reports one clear warning per repo and run, and does not fail the command (exit 0); an element failure or any other failed repo check still exits 1. On a readable repo the element is marked `gone` with `gone_reason = not_found` and `gone_at` (migration 11); gone rows with reason `access` or without a reason (marked before migration 11 on a lost-access repo) are reset and read again when the repo answers, while `not_found` stays gone. 403/429 on an element remain transient and pending.
- **`mool activity export` works on a `github.db` from before the coordination migrations** — the read-only export no longer assumes `github_project_items.project_id` exists: a legacy database is not migrated, legacy board cards come out with `project_id: ""` and `fields: []`, and `references`/`events` are empty as the schema documents.

### Upgrade notes
- **Coordination features are opt-in in 1.40:** `[github] board_fields = true`, `[github] status_history = true` and `[github] references = true` (all `false` by default). A default config spends no more than 1.39.1 and keeps the lite Projects read; enable the three options to populate the full coordination dataset (`coordination.v1` 1.1 / `activity.v1` 1.1), then run `mool repo backfill-issue-events` manually if older timeline history is wanted. `remote_commits` remains off by default. The new options are omitted from `config.toml` unless they are `true`.
- `github.db` migrations 9, 10, 11, 12, 13 and 14 run automatically on the next start (`mool daemon restart`); all are additive and keep existing rows. Cached issues and PRs get their timeline history with `mool repo backfill-issue-events --all-registered` (default limit 100 per run, rerun to continue; `--missing` is the default and `--all` re-reads every cached element least-recently-read first; `--pause SECONDS` paces the API calls); rerun it after migration 12 to fill the GraphQL Project status history of elements whose REST timeline was already marked (their new `status_fetched_at` marker starts NULL); elements answered 404/410 on a readable repo are marked `gone` (`not_found`) and do not make the command fail, an inaccessible repo (HTTP 403/404) leaves everything pending and is reported without failing the run (exit 0), and elements previously marked `gone` on a lost-access repo are retried once the repo answers. With `[github] references = true`, cached issues fill their hierarchy automatically across polls (50 per poll) or with `mool repo sync --all`; issues GitHub does not return are marked processed (`not_found`). External codes are opt-in through `[github] reference_patterns` in `config.toml` and also need `references = true`; nothing is extracted without them. The GraphQL quota guard and board-failure freshness need no action; a board read that failed keeps its previous cards and shows up in `activity.v1` as `freshness.boards` with its note and failure count until a successful read. New optional `[github] project_interval_seconds` (default 60) and `[github] project_full_refresh_minutes` (default 30) tune the Projects poll; owner-level board lists are now cached 10 minutes instead of 60 s, so a newly created unlinked owner board appears within ~10 min instead of ~1 min. With `board_fields = true`, the first Projects cycle after upgrading runs one full read of each board (migration 14 starts with `project_updated_at` NULL); later cycles skip unchanged boards by `updatedAt`. `event_id` of `closed`/`reopened` keeps its source-specific value (numeric REST id vs GraphQL node id); consumers matching across sources should use the additive `events[].event_key`.
- REST quota: existing hosts need no action; `issues_interval_seconds` now defaults to 60 s instead of 15 s (set `[github] issues_interval_seconds = 15` to restore the old cadence), milestones are fetched with an ETag instead of unconditionally, changed issues and comments stop paging at known items, and `min_remaining = 0` keeps the previous no-pause behavior. ETags are in memory: the first poll after `mool daemon restart` is a charged `200` per repo, then `304`. With `hide_project_names`, the production view adds no new GitHub-only rows: it stays at the 1.39.1 rows (remote-only repos with activity in the window, labels masked) and no extra data is surfaced. Test or preview daemons that only need stored screens/API should use `--no-harvest` (or `MOOLMESH_NO_HARVEST=1` / `[daemon] no_harvest = true`) so they spend no GitHub quota; `/health` reports `"mode": "no-harvest"`.
- Container and secret changes need no action for existing hosts. In containers, `mool daemon start` now stays in the foreground automatically (and on `SIGTERM` exits cleanly); set `[daemon] github_only = true` or `MOOLMESH_GITHUB_ONLY=1` for a GitHub-only container with no local agent watchers. Use `GITHUB_TOKEN_FILE` / `*_FILE` (or `file:`/`env:` values) instead of literal secrets when mounting them. `[github.tokens]` and `[github] remote_commits` are opt-in and off/empty by default; enabling `remote_commits` also requires the token's Contents read permission. `mool snapshot export` keeps producing the same bytes, so mool-ops needs no change; `activity.v1` is a new separate export for the coordination/sentinel side (its `1.1` revision is additive: new optional fields and the optional `--reference-sources` filter; existing `1.0` keys keep their names and shapes).

---

## [1.39.1] — 2026-12-25

### Fixed
- **GitHub REST quota** — `GET /repos/{owner}/{repo}/milestones` now sends `If-None-Match` and the harvester stores its ETag (`_etags["owner/repo/milestones"]`): an unchanged repo answers `304`, spends no REST quota and skips the upsert (before, 53 repos polled every 60 s were 3,180 uncached requests/h). The ETags live in memory, so the first poll after a restart is a `200` per repo and then `304`s. The issues/PRs poll stops paging as soon as a full page reaches items strictly older than the newest `updated_at` already seen (the list is sorted `updated` desc); the full backfill (`max_pages=None`, `repo sync --all`) still reads every page.

### Added
- **`[github]` REST controls** — `issues_interval_seconds` (default `15`, the previous hard-coded constant: a `304` does not spend, so the default keeps change latency), `milestones_interval_seconds` (default `60`) and `min_remaining` (default `0`, never pause). When the last REST response leaves `X-RateLimit-Remaining` below `min_remaining`, the next REST call waits until `X-RateLimit-Reset` (+1 s), logged once per window; GraphQL has its own points quota and is never paced by it. Defaults are omitted when writing `config.toml`, so existing configs stay byte-identical.

### Upgrade notes
- Patch release on 1.39.x: no action required. The `304` paths and the pagination cutoff are automatic; the optional knobs live under `[github]` in `~/.moolmesh/config.toml` and take effect after `mool daemon restart`.

---

## [1.39.0] — 2026-12-25

`/api/tmux` for agents: filters, clear `400` errors and a JSON Schema. Additive only: `version` stays `1`, no values renamed, no new dependencies and no migrations.

### Added
- **Filters on `GET /api/tmux`** — `?light=rojo|ambar|verde|gris`, `?attention=1` (red and amber, the same semantics as the MCP tool's `only_attention`) and `?host=<name>`, combined with AND. Windows, sessions and hosts left empty are pruned, `counts` stays global, and a `filter` object echoes the normalized request (`{light?, attention?, host?}`), present only when at least one parameter was sent. Invalid values, unknown parameters, the same parameter repeated with conflicting values and unknown hosts answer **400** with JSON `{"error", "param", "accepted"}`; the same filter function is shared with the MCP tool.
- **`GET /api/tmux/schema`** — JSON Schema (draft 2020-12, `$id` `/api/tmux/schema`) of the `/api/tmux` document, with a description per field and the enums of `state`, `attention`, `light`, `category`, `activity` (documenting that the pane `activity` is `trabajando|quieto|muerto` while the window `activity`/`light` is a summary colour `verde|ambar|gris`), `host.status` and `agent.confidence`. Served by both the standalone tmux server and the daemon when `[tmux] enabled = true` (otherwise 404). The document adds `"schema_url": "/api/tmux/schema"`; `version` stays at 1 (additive).
- **Docs for agents** — `docs/TMUX.md` / `docs/TMUX.es.md` add an "API for agents" / "API para agentes" section (filters, 400 JSON examples, schema endpoint and `schema_url`, enums table with the window vs pane difference, and the note that unifying the vocabulary would be an opt-in `version: 2` that is not implemented).

### Fixed
- **Query strings on `/api/tmux` no longer answer 404 in the daemon** — the dashboard router matches `/api/tmux` with an optional query string (as the standalone tmux server already did), so `/api/tmux?light=rojo` and `/api/tmux?` reach the handler instead of 404.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart` (and `mool tmux serve` if you use it), then restart open agent sessions so their MCP servers load the new code.
- `GET /api/tmux` now accepts `light`, `attention` and `host`, and answers `400` with `{"error", "param", "accepted"}` to an invalid value, an unknown parameter or an unknown host: a client that appended its own query parameters must drop them. Without parameters the document is the same apart from the new `schema_url`; `version` stays `1`. The JSON Schema lives at `GET /api/tmux/schema`.

---

## [1.38.0] — 2026-12-25

UX pass for the `/tmux` view: an attention board as an alternative view, layout fixes, configurable columns and density, activity and keyboard tools, and new API fields. No new dependencies and no migrations.

### Added
- **Attention board in `/tmux`** — an alternative view, chosen with `Vista: por máquina | atención` and stored per browser (`tmux:view`, default `hosts`, so the usual view does not change). Panes are grouped into **Te necesita**, **Para revisar**, **Trabajando** and **Quietos** (folded by machine), each column oldest first by `state_since_s`; it respects the machine, category, mute and attention filters, and stacks on mobile.
- **Columns and density in `/tmux`** — a second control row below the toolbar exposes `Columnas: auto / 1 / 2 / 3 / 4 / 5` and `Densidad: cómoda / compacta / mínima`. `auto` keeps `repeat(auto-fill, minmax(360px, 1fr))` (one column on small screens) and `N` sets `repeat(N, minmax(0, 1fr))`; on screens ≤ 600 px only `auto`, `1` and `2` are offered. Columns are stored per browser in `tmux:columns:desktop` (width > 600 px) and `tmux:columns:mobile` (≤ 600 px), both defaulting to `auto`, and follow resize. Density (`tmux:density`, default `comoda`) keeps the current look by default; **compacta** renders each pane on one line (light dot, `tmux_id`, provider/command, phrase cut to six words with `…`, age) with the same popover on click, folds quiet gray panes per window into a clickable, non-persisted `▸ n quietos`, keeps red, amber and working panes visible, and shows the window summary and last activity on one line; **mínima** shows only each window's header with its clickable dot strip and light counts. Changing density preserves scroll and the 5-second poll keeps it; `data-density` and `data-columns` are exposed on `<body>` and `#hosts`.
- **Activity, keyboard, search and deep links in `/tmux`** — the live panel adds a **frases** chip (on by default, persisted in `tmux:live-filters`; off removes `frase` from `kinds` and hides phrase events); alternating consecutive state transitions of the same pane within 10 minutes (3+ events) collapse into an expandable `X ↔ Y ×N en 10 min` entry; global keyboard shortcuts (`n`/`p` next/previous red, `a` next amber, `/` search, `0` all machines, `1`–`9` only machine N, `f` attention filter, `v` mark focused/popover pane seen, `Enter` open popover, `?` shortcuts help, `Escape` close) with a help dialog; local accent-insensitive search in the toolbar with a match count (it filters both the host view and the attention board); and `#pane=<key>` deep links that open the popover and stay in sync with the address bar (live-panel entries link to them).
- **New `/api/tmux` fields and card details** — panes now expose `provider` (agent provider from the pattern registry), `state_since_s` (seconds since the pane's light last changed, in memory, null when there is no attention data) and `unchanged_since_s` (seconds since the daemon first saw the current unchanged screen; `changed_ago_s` is null when the screen never changed since the daemon started). Agent cards show the provider instead of a raw version (`agent.provider`, then `provider`, then the command unless it is a pure version such as `2.1.348`, which shows `agente`), a change chip that reads `cambió hace X` or `sin cambios hace ≥ X` and is omitted without data, and a dashed time-in-state chip (`rojo hace 12 min`, `para revisar hace 3 min`, `trabajando hace 2 min`; only red, amber and working panes show it).

### Changed
- **Live panel filters are collapsible and window chips on demand** — the filter block starts collapsed as `▸ Filtros (n activos)` (state in `localStorage` `tmux:live-filters-open`), where `n` counts filters that differ from the defaults, and window/project label chips live under `▸ ventanas (n)` opened on demand; **Ahora** and **Actividad** stay visible at the top.
- **`/api/tmux/activity` `kinds` reflects both chips** — the page sends `kinds` without `indicacion` when the indications chip is off and without `frase` when the phrases chip is off; the server filters history, `now`, `feed`, `last` and `last_attention` by `kinds` as before.
- **Popover and docs** — the popover merges signal reasons and reason text into a single **Motivo** row and shows `Cambió` or `Sin cambios` with the new ages; `docs/TMUX.md` / `docs/TMUX.es.md` document the view controls, density modes, attention board, collapsible panel, activity grouping, shortcuts table, search, deep links and new API fields.

### Fixed
- **The live panel covered the header and the attention filter** — with the panel open on desktop, `header` (with `Última actualización`) and `.toolbar` (with `solo lo que requiere atención`) sat under the fixed panel. Now nav, header, toolbar, view controls, legend, category filters, server error and main all reserve the panel's width (`--side-width`, 28 px when collapsed), and below 1024 px (previously 900 px) the panel becomes a drawer instead of squeezing the page to a narrow column at ~900 px.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart` (and `mool tmux serve` if you use it), reload `/tmux`, then restart open agent sessions so their MCP servers load the new code. The new view, column and density choices are kept per browser and start with the previous layout.

---

## [1.37.1] — 2026-12-24

Hardening of the dashboard and tmux HTTP surface (#170), privacy modes for the `/tmux` view, and a machine filter in the live panel. No new dependencies and no migrations.

### Security
- **The dashboard and the tmux server drop CORS and check the `Host` header on every request (#170).** Responses (JSON, SSE, HTML and writes) no longer carry `Access-Control-Allow-Origin`, so the dashboard is used from its own origin; a page on another origin can no longer read the API. Every request (`GET`, SSE, `POST`) to the dashboard or `mool tmux serve` must arrive with `Host` equal to `localhost`, `127.0.0.1`, `::1`, an explicit bind host (not a wildcard) or this machine's name; anything else answers **421** with `{"ok": false, "error": "Host no permitido"}` and logs one warning per rejected host. Non-local names (a tailnet / MagicDNS name, a LAN IP, a reverse-proxy host) go in the new `[dashboard] allowed_hosts` in `config.toml`, shared by the dashboard and the standalone tmux server (for example `allowed_hosts = ["devbox.example.ts.net", "100.64.0.10"]`).

### Added
- **`[tmux] privacy = "shared" | "own" | "off"`** (`privacy_terms`, `privacy_file`) chooses what the `/tmux` view hides and excludes from the LLM: `shared` (default) uses the shared `denylist_file`, `own` uses `privacy_terms` plus `privacy_file` (default `~/.moolmesh/tmux-privacy-denylist.txt`), and `off` hides nothing in the view. The view's list also decides which session messages from `events.db` reach the LLM for `/tmux` phrases: `shared` excludes the shared denylist, `own` decides by its own list, and `off` sends them too; screen and session text still pass through secret redaction, and a cloud LLM logs `[tmux] privacy = <mode>: la pantalla y los mensajes de sesión de los proyectos de la denylist compartida también van a <name>` at start. Only the MCP tool `get_tmux_overview` (and the rest of MoolMesh) always applies the shared denylist: those panes come out private without phrase, project, location or window summary.
- **Machine filter in the live panel.** Machine chips (4-character abbreviation plus name) filter server-side through `hide_hosts`/`only_host`: click hides or shows, Alt+click or double click leaves only that machine, **mostrar todas** clears it; the **aplicar también a la vista principal** switch (off by default) applies only that machine filter to the main view. Each entry shows the machine's abbreviation before the project, project chips are grouped by machine, and `hide_labels`/`only_label` accept `host/label` (a bare label still applies to every machine).

### Changed
- **`/api/generate-reports` is POST-only behind the same-origin write gate (#170).** `GET` answers **405** with `Allow: POST`; `POST` requires `Content-Type: application/json`, a same-origin `Origin` when present and a JSON object body such as `{}`.
- **`mool doctor` exits 1 when a check fails (#170).** Warnings (no GitHub token, daemon not running, stale MCP servers) do not count and keep exit 0.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`, then restart open agent sessions so their MCP servers load the new code.
- **`[dashboard] allowed_hosts`:** anyone reaching the dashboard or `mool tmux serve` through a name that is not local (a tailnet name, a LAN IP or a reverse-proxy host) must add it to `allowed_hosts` under `[dashboard]` in `config.toml`, or requests answer 421.
- **No CORS:** a page served from another origin can no longer read the API; use the dashboard from its own origin (or proxy it under the same origin).
- **`/api/generate-reports` is POST-only:** update scripts that called it with GET; send a JSON object such as `{}`.
- **`mool doctor` exit code:** it now exits 1 when a check fails (warnings still exit 0); update scripts that relied on the old code.

---

## [1.37.0] — 2026-12-24

The tmux observer: a `/tmux` view, `mool tmux status|serve|demo` and the MCP tool `get_tmux_overview`. It only reads tmux, keeps its own `~/.moolmesh/tmux.db` and is off by default. No new dependencies; no migrations of `events.db`, `workspace.db` or `github.db`.

### Upgrade notes
- `uv tool upgrade moolmesh --no-cache` (or `pipx upgrade moolmesh --pip-args=--no-cache-dir`), then `mool daemon restart`. Open agent sessions keep their old MCP server until they restart.
- **Off by default.** Set `[tmux] enabled = true` in `config.toml` and restart the daemon; `mool tmux demo` creates a throwaway session to try it, and `mool tmux serve` runs the view alone. Without `[[tmux.llm_servers]]` the view shows only the programmatic signals.
- **A cloud LLM is opt-in.** A non-local `[[tmux.llm_servers]]` entry receives redacted pane content outside the machine; startup logs a warning for each one.
- `~/.moolmesh/tmux-patterns.toml` is optional; the defaults cover Claude Code and OpenCode (verified) and Codex, Gemini, Qwen, Pi, Cursor and Antigravity (best effort).

### Added
- **Rule A: a finished turn asks for review only by origin** — a turn that finishes amber (`para_revisar`) only when its last instruction was yours (`tuya`, typing within 30 s) or of unknown origin; an automatic instruction finishes grey, and automatic instructions still enter the history as `indicacion` events. Review lasts `[tmux] review_expires_minutes` (default 60, previously 8 h). Pending reviews are saved in the new `tmux_review` table (`AttentionTracker.pending_reviews` / `restore_reviews`, `save_reviews` / `load_reviews`) and survive a service restart while fresher than the expiry; a seen mark or seeing it clears them. Opening a pane's popover on `/tmux` now counts as seen (`POST /api/tmux/seen` once per opening and refresh).
- **Question for the user turns red** — a quiet agent whose last message (after the last user message in `events.db`, read-only via `last_agent_turns`) ends with a question for the user shows `te necesita: te hizo una pregunta`. Only the last paragraph counts (plus the previous one when the last is an options list): strong when there are 2+ numbered/lettered/bullet options plus `?` or a decision phrase, or a `[question] asks` phrase matches; weak when it simply ends with `?`; a rhetorical question mid-text does not count. Results are cached 15 s. It turns off when seen or when a new instruction makes the user the last word. Today doubtful cases also turn red (when in doubt, red); LLM confirmation is pending.
- **Optional tmux role `@mool-role`** — an advanced, opt-in tmux user option read as field 19 of `list-panes` (20-field format; older 19/17/15-field rows still accepted); never inferred from names or folders. `supervisado` makes every finished turn of that pane ask for review, whatever its category, `silencioso` none, `auto` (default, also empty/unknown) follows rule A. Set it with `tmux set-option -p @mool-role silencioso` (or `-w` for a window and `-s` for a session; tmux inherits it). It only affects finished-turn review, not red conditions.
- **Agent pattern registry (TOML)** — `hub/tmux/patterns_default.toml` inside the package, merged with an optional `~/.moolmesh/tmux-patterns.toml` (stdlib `tomllib`, no new dependency): per agent `commands`, `process_args`, `needs_you`, `working`, `error`, `verificado`, plus `[general]`, `[shell]`, `[question]` and `[categories]`. A user list replaces the default key list, a `_extra` key appends, `verificado` replaces, and a new `[agents.<name>]` table adds an agent; invalid TOML or regex falls back to defaults with a warning. `process_args` recognises agents running under `node` (matched descendant argument substrings only, kept in memory), and defaults now cover `agy`/Antigravity and keep the flow words generic (`monitor`, `status`, `dashboard`, `watch`). `hub/tmux/question.py` uses `[question]`; categories use `[categories]`. Defaults are verified (`verificado = true`) only for Claude and OpenCode; the rest are best-effort (`false`).
- **LLM endpoints as first-class config** — `[[tmux.llm_servers]]` adds `key_env` (read before `key_file`/`key_var`), per-server `timeout` and `max_concurrent`, and `local`; docs include examples for Ollama (`http://localhost:11434/v1`), LM Studio (`http://localhost:1234/v1`), vLLM (`http://localhost:8000/v1`), OpenAI (`https://api.openai.com/v1`, `key_env = "OPENAI_API_KEY"`) and OpenRouter (`https://openrouter.ai/api/v1`, `key_env = "OPENROUTER_API_KEY"`). A non-local server is classified as cloud and **opt-in**: redacted pane content leaves the machine, so startup logs `[tmux] el servidor LLM <name> no es local: se le manda contenido redactado de los panes fuera de esta máquina (opt-in)` and `/api/tmux` reports `cloud: true` per server (`local = true` overrides detection).
- **`mool tmux demo [--stop]`** — creates a disposable local tmux session `mool-demo` with fake bash scripts (no real agents, no network, no LLM) in a temp directory (`$XDG_RUNTIME_DIR` or `tempfile`): window `agentes` (working spinner with `esc to interrupt`, permission prompt, finished pane ~20 s), `build` (failed command leaving `Error:` / `FAILED` and an inactive shell) and `sistema` (`top`/`htop` and a fake `serve` log every 2 s). Warns instead of overwriting an existing session; `--stop` kills only `mool-demo`; without `tmux` exits 1 with a clear message; prints how to view and delete it.
- **Example setups (docs)** — `TMUX.md` / `TMUX.es.md` add copyable configuration templates, not program modes: **supervisor** (rule A, optional local LLM), **solo-alertas** (agents with `@mool-role silencioso` plus a short `review_expires_minutes`) and **silencioso** (uninteresting windows muted plus `silencioso`). Docs also cover the new tables, rules, pattern registry, demo and server examples; headings stay at parity in both languages.
- **Attention filter and "📨 indicación" events** — `/api/tmux/activity` now accepts `attention=1`, `hide_cats`, `hide_labels`, `only_label` and `kinds` (plus `since`/`before`/`limit`) and applies them on the server to `now`, `feed`, `last` and `last_attention`. The live panel sends those filters on the initial load, `since` polling and `before` paging, reloads history from scratch when a filter changes (client-side filtering remains as fallback for an old server), adds an **indicaciones** chip (on by default, persisted in `localStorage`; off removes `indicacion` from `kinds`), and renders `indicacion` events in a dim own style. With the attention filter on, only attention-axis events remain (needs/review plus `visto`/`resuelto` resolutions); when empty it shows `nada te necesita ahora · lo último que te necesitó: <etiqueta> <tmux_id> hace X` from `last_attention` or `nada te necesitó todavía`; without the filter the E06 message uses the already-filtered `last`. New `kind = "indicacion"` events (`📨 recibió indicación (tuya|automática): <first 80 redacted characters>`) come from new human user messages in `events.db` (read-only, one grouped query; tool calls, empty/placeholder and tool-result texts ignored) with an input-box fallback when the box empties and the pane starts working within 2 sweeps (deduplicated against DB messages within 20 s). Origin is `tuya` when typing happened within 30 s, otherwise `automática`; private panes and the fallback carry no text, `hide_project_names` masks names, muted windows are skipped, events collapse within 10 s per pane, they never go to Qwen, and a new input box leaves **nothing** for the LLM (no text and no `[texto escrito sin enviar]` marker).
- **Activity history and "tú escribiendo"** — `/api/tmux/activity` now serves a configurable history (default **24 h**, new `[tmux] feed_hours`) from `history` plus the new `tmux_feed` table, with `since`, `before`, `limit` (100 default, 500 max), `more`, `last` and event `kind` (`estado`, `frase`, `escribiendo`). Phrase events are recorded only when the redacted phrase actually changes, at most one every 150 s per pane; `escribiendo` is recorded on the transition into typing. Typed input stays inside `hub/tmux/screen.py`: Claude (last `❯` line, grey `ESC[2m` suggestion cut) and OpenCode (box `┃` lines above `╹▀`, gray placeholders dropped) extract it only for a SHA-1 `input_hash`; `screen.normalize` removes it from the normalized screen (leaving only the empty prompt/box, no marker and no text) and never stores or sends it. Typing counts only when the input changes between sweeps, clears after `typing_idle` (15 s default) or an empty box, marks the pane seen (auto `tmux_seen`, so amber clears), never turns the pane green, shows `tú escribiendo` as the reason, and appears first in the live "Ahora" list with a `✍️ escribiendo` chip. The live panel now loads 24 h of history grouped into `hace minutos` / `última hora` / `hoy` / `ayer` / `antes`, pages backwards on scroll (`before` + `limit`) while `more`, merges `since` polling without duplicates, applies the category/project/attention/muted filters to history too, renders `frase` events in a slightly dimmer style and `escribiendo` as `✍️ tú escribiendo`, and never shows "sin datos": it shows `sin movimiento en X min · lo último: <label> <tmux_id> hace Y` or `todavía no hay historial`. Under `hide_project_names`, `/api/tmux` masks `name`/`label`, serves hashed window keys `host:session:#<sha1(name)[:10]>` (accepted by the write endpoints and resolved to real keys), masks visible texts with `mask_visible_names`, and `/api/tmux/activity` plus the phrase feed do the same; typed input and screen text are never stored.
- **Tmux observer** — a new `/tmux` view and `mool tmux` command read the tmux panes of this machine and of remote hosts over SSH (read-only: `list-panes` and `capture-pane`, never a write; `BatchMode`, one `ssh` command per host and sweep). Captures keep colours only to drop Claude Code's grey input suggestion and never store screen text; each pane's descendant process base names are read in memory (never stored) for classification and agent mapping. Each pane gets a traffic light (red/amber/green/grey), a category (`agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh`, `otro`) deduced from command, processes and title and correctable by the LLM until the command or its processes change, a short Spanish phrase with a hint and character cap per category, and a window summary, from a user-configured OpenAI-compatible LLM endpoint with failover (at most 2 concurrent requests per server, only when content changed); idle shells and private panes use programmatic phrases without calling the LLM. Every agent provider is mapped to its MoolMesh session — Claude exact through its registry, the rest `probable` by provider, folder/project tree and activity, with timing ties and no mapping when still ambiguous — and carries its confidence and last-event age. The page shows category-shaped cards, the programmatic signals, phrase age, detail/location, the redacted pane tail on click, and a live right sidebar ("Ahora" and "Actividad" from the history, fed every 5 s by `/api/tmux/activity`; clicking an entry scrolls to the pane and highlights it). Secrets are redacted before any LLM request, a pane in the `privacy-denylist` sends no content ("oculto por privacidad"), `hide_project_names` is respected, and the API key is read at run time from a file and a variable, never stored in config.
- **`mool tmux status [--json]`** prints one line per pane (or the `/api/tmux` JSON document), and **`mool tmux serve [--host H] [--port P]`** starts a standalone tmux-only server (`/tmux`, `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane`, `/health`) without the daemon's watchers; it listens on localhost (`127.0.0.1`) by default.
- **`~/.moolmesh/tmux.db`** — a new, separate SQLite database for the current snapshot, category corrections and history with retention; `events.db`, `workspace.db` and `github.db` are untouched, and screen text or process names are never stored.
- **`get_tmux_overview` MCP tool** — read-only snapshot from `tmux.db` (lights, categories, phrases, summaries and mapped-agent confidence; `only_attention` keeps red/amber); it never collects tmux, calls an LLM or includes screen text.
- **Two-axis traffic light (Model B)** — each tmux pane now has an **activity** axis (`trabajando` / `quieto` / `muerto`) and an **attention** axis (`te_necesita` / `para_revisar` / `nada`) instead of a single light. Attention rules (dead, permission prompt, stuck, error, finished for review) and activity signals are combined into the pane colour with hysteresis on amber/grey entries and a seen state; the window shows an activity dot, `needs`/`review` counts and a dot strip instead of "worst light". The LLM no longer proposes a colour: the prompt and validation ask only for the phrase, detail and optional category correction (`semaforo` removed).
- **Seen and mute** — "seen" clears amber immediately. It is marked automatically when an attached client is active on the finished pane (`list-clients` activity plus `pane_active`/`window_active`/`session_attached`), or manually with the page's **marcar visto** / **marcar todo visto** actions. `tmux.db` has two new tables of MoolMesh's own state: `tmux_seen` (pruned after 2 days) and `tmux_muted`; a muted window is collapsed and dimmed in the view, hidden from the live panel, and never sent to the LLM. New `[tmux] muted = ["host:session:window", ...]` config list plus `POST /api/tmux/seen` and `POST /api/tmux/mute` — JSON-only (`application/json`), same-origin checked, 16 KiB body cap, with 200/400/403/404/415 responses; they only write those two tables in `tmux.db` and never touch tmux, `events.db`, `workspace.db`, `github.db` or provider data.
- **tmux page updates** — deterministic project colour labels (FNV-1a 32-bit → 12 curated tones avoiding the traffic-light hues, with accessible dark/light text), a colour chip at the left of each live-panel entry, top counters **te necesitan / para revisar / trabajando / quietos**, red border only on `needs > 0`, per-pane reason text, and a **marcar visto** button in the `para_revisar` popover. Live-panel filters (categories with `monitor_flujo`/`monitor_sistema` off by default, project chips with click hide / Alt-or-double-click only / **mostrar todos**, and **solo lo que te necesita o está para revisar**) and main-view category chips are stored per browser in `localStorage`; two-axis live events (`empezó a trabajar`, `terminó`, `te necesita`, `visto`), `activity.py` with `muted` exclusion and `hide_project_names` masking, tab title `(n) Terminales` (needs + review) and a canvas favicon (red / amber / grey). "Cambió hace X" now ignores spinners, clocks, counters, durations and percentages in the normalized fingerprint and shows unknown on first sight.
- **Custom tab order** — drag a tab card by its handle (mouse or touch; ↑/↓ from the keyboard, 📌 pin to top) to reorder the `/tmux` view; the order is saved per session in `tmux.db` through `POST /api/tmux/order` (same-origin JSON, like seen and mute), so every browser sees the same order. tmux numbers never change, new windows go last by index, and "back to tmux order" resets it. Also: softer project labels in the pane-chip style, a live panel resizable by dragging its edge (220 px to half the viewport, remembered per browser), and window numbers (`N · name`) always on the cards.
- **Config** — optional `[tmux]` section (`enabled`, `hosts`, `local_interval`, `remote_interval`, `capture_lines`, `max_chars`, `agent_max_chars`, `max_per_server`, `history_days`, `feed_hours`, `review_expires_minutes`, `denylist_file`, `dashboard_url`, `ssh_options`, `muted`) and `[[tmux.llm_servers]]` entries (`name`, `url`, `model`, `key_file`, `key_var`, `key_env`, `timeout`, `max_concurrent`, `local`).

---

## [1.36.7] — 2026-11-06

Documentation pass, and a clearer log line. No new dependencies, no migrations, no behavior change.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`. Nothing else to do.

### Documentation
- README and README.es: a "How it looks" / "Cómo se ve" section (the dashboard, the portfolio, the `mool` CLI, MCP, digests, batch reports and the exports for mool-ops, and where to look at each), and a "Relation to mool-ops" / "Relación con mool-ops" section with its contract (`snapshot.v1`, `effort.v1`). The Roadmap row, `docs/schema/`, `docs/proposals/mool-ops/` and AGENTS §9 now say that mool-ops lives in `fmicalizzi/mool-ops`, private until its first release.

### Fixed
- **The #149 recovery log read "0 carpetas borradas ya atribuidas a un repo se conservan" on a second pass** (#161, #149). The number counted only the removed folders registered in that pass, so a later pass said 0 even with hundreds already registered. The line now reads "N carpetas borradas ya atribuidas a un repo se registran ahora (M ya estaban registradas)", with M counted from the rows the pass already reads. Only the log text changed: nothing is registered, kept or attributed differently.

---

## [1.36.6] — 2026-11-05

One urgent fix for 1.36.5. No new dependencies and no migrations.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`, then restart open agent sessions so their MCP servers load the new code.
- **If 1.36.5 stopped attributing** (the log shows `'_NullSessionSink' object has no attribute 'link_sessions'` on every pass), the re-derivation that 1.36.5 started resumes on the first pass after the upgrade. It reuses the backup it already took. Nothing to do by hand, and no data was lost: events kept being ingested meanwhile.

### Fixed
- **The attribution cycle failed on every pass on a machine with Codex sub-agent sessions (#165).**
  - The #161 scan of the agents' session files parsed them with a stand-in store that lacked `link_sessions`, which Codex calls for a sub-agent session (#65).
  - As a result, the 1.36.5 re-derivation never finished and the portfolio stayed frozen.
  - The stand-in now absorbs every store call. Each session file is guarded on its own: a file that fails is counted as unreadable and the scan goes on. A failing scan falls back to no transcript evidence instead of stopping the attribution.

---

## [1.36.5] — 2026-11-05

Portfolio fixes for removed worktrees and agent scratchpads, and `mool device` in English. No new dependencies. One additive `workspace.db` migration (9), followed by one automatic re-derivation that backs the database up first.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`, then restart open agent sessions so their MCP servers load the new code.
- **Removed worktrees (#161):**
  - The first daemon pass after the upgrade backs up `workspace.db` to `~/.moolmesh/backups/` and recomputes the attribution once.
  - Before that, it reads the `git worktree add` commands from the agents' own session files. Access is read-only, and only files that mention `worktree` are parsed.
  - It is resumable if cut, and it does not run again. The counts go to `hub.log`. It takes seconds.
- No config change is needed. A folder named like a worktree with no readable `git worktree add` stays as it is: no command, a path with a variable, or a piped command. `project_aliases` stays the manual fallback.
- In `mool device show`, the field labels changed: `file`, `label`, `created`, `machine`.

### Fixed
- **Worktrees removed before 1.36.3 still showed as repo-less projects (#161 A).**
  - #149 read only the capped summary of a shell call, which cuts the worktree path. A removed worktree now folds into its repo from the full `git worktree add` command, resolved against the cwd of the session that ran it.
  - Every provider whose tool call carries the command keeps it whole for a shell call that adds a worktree: Claude, Codex, Qwen, OpenCode, Pi and Antigravity. So a worktree created and removed between two polls folds too.
  - Older history is read once from the session files.
  - It never goes by folder name, and evidence that names two repos for one path folds nothing.
  - A scratchpad whose session ran in a removed worktree folds into that repo.
- **Throwaway git repos were projects (#161 B).** A git repo without a remote that an agent creates in its scratchpad now folds into the session's project. One under an OS temp root shows as temporary. A repo with a remote stays its remote's project wherever it was checked out.
- **Linux scratchpads were unclassified (#161 C).** The harness scratchpad is matched by its shape, `<tmp>/claude-<uid>/<encoded-cwd>/<session-uuid>/`, on macOS, Linux or any `$TMPDIR`. The same goes for the harness tooling folders. macOS behaves as before.
- **`mool device init` and `mool device show` print in English** (#156 follow-up). Exit codes and the `id` lines do not change. The test that guards the export messages covers them too.

---

## [1.36.4] — 2026-11-05

One fix. No new dependencies and no migrations.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`, then restart open agent sessions so their MCP servers load the new code.
- If a script matches the text of these errors, match the exit code or the `reason` instead. Only the text changed.

### Fixed
- **Export messages in English (#156):** the errors and warnings of `mool snapshot export` and `mool effort export` were in Spanish while the rest of the CLI is in English, and tools such as mool-ops embed them in their own output. That includes the device errors `effort export` shows and the error text of the MCP tool `get_snapshot`. Reasons and exit codes do not change. A test scans the source so Spanish messages can't come back.

---

## [1.36.3] — 2026-11-05

Three fixes. No new dependencies. One additive `workspace.db` migration (8), followed by one automatic re-derivation that backs the database up first.

### Upgrade notes
- `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`), then `mool daemon restart`, then restart open agent sessions so their MCP servers load the new code.
- **Removed worktrees (#149):**
  - The first daemon pass after the upgrade backs up `workspace.db` to `~/.moolmesh/backups/` and recomputes the attribution once.
  - Work done in a git worktree that was later removed goes back to its repo, but only with stored evidence: an edge already attributed to the repo, the repo's `.git/worktrees` entry, or a `git worktree add` that a session ran from the repo.
  - It never goes by folder name. A deleted folder with no evidence stays as it is.
  - If the pass is interrupted, the next one resumes without a new backup. The counts are logged in `hub.log`. It takes seconds.
- Nothing else to do.

### Fixed
- **Removed git worktrees showed up as separate repo-less projects (#149).**
  - Attribution answered from what was on disk at the time, so a removed worktree fell to `path_hash`. Any later full re-derivation could also downgrade work that had been attributed correctly.
  - MoolMesh now records every git root it sees on disk (`known_git_roots`, migration 8). A linked worktree also records its main checkout.
  - A directory under a recorded root that no longer exists keeps the recorded identity.
  - A session that touched both the checkout and the worktree counts once for the project.
- **PyPI showed no project description (#152).**
  - `pyproject.toml` had no `readme`, so the package page was empty. That includes 1.36.2, which was released to show the new README.
  - The README is now the package description. Its links and images are absolute GitHub URLs, so they work on PyPI.
  - A test guards the field, the links and, when setuptools ≥ 77 is available, the built metadata.
- **Tracebacks from `mool query` and `mool sessions` on a clean install (#153).**
  - Before the daemon's first start there is no event database. In that state, `mool query …` and `mool sessions --json` now print `{"error": "no_data", "message": …, "hint": "mool daemon start"}` on stdout and exit 1, the same convention as `snapshot export` / `effort export`. They do not create the database.
  - Without the optional `mcp` SDK, `mool query` no longer prints a traceback on stderr. The warning now appears only when the MCP server starts.
  - Both behaviors are in the README.

---

## [1.36.2] — 2026-11-05

Documentation only. No code changes, no new dependencies, no migrations.

### Upgrade notes
- Nothing to do: the package is unchanged apart from its version and the README shown on PyPI. As always: `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or `uv tool upgrade moolmesh --no-cache`).

### Changed
- **README:** one "Updating" section (a generic command plus a short "coming from an older version" list with only what still needs an action), the roadmap table through v1.36, a CLI reference checked against `mool --help` (adds `backfill`, `sessions`, `export`, `link`, `chain`, `detect-links`, `workspace`, `query chain`), all 24 MCP tools, the real `/health` payload and every file under `~/.moolmesh/`.
- **README.es:** section-by-section parity with the English README.
- **VISION_ROADMAP (EN/ES), ROADMAP, mool-ops DECISIONS:** state matches what shipped; the mool-ops engine lives in its own repository and reads MoolMesh only through `mool snapshot export` and `mool effort export`.
- **AGENTS.md:** a per-release documentation checklist — a user-visible change without its documentation does not ship.
- **Landing page:** fallback version and shipped agents (Pi, Antigravity). **docs/PROVIDERS.md:** `mool mcp setup antigravity` shipped in 1.33.0.

---

## [1.36.1] — 2026-11-05

One fix. No new dependencies, no migrations.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`

### Fixed
- **Snapshot without a zone** (#146): with `[user] timezone` unset,
  `mool snapshot export` wrote `"timezone": ""`, so a consumer such as the
  mool-ops engine could not check which local day the numbers used. It now
  writes the system zone's IANA name, or `"UTC±HH:MM"` if the system zone
  cannot be named. The numbers do not change: they were already bucketed in
  the system zone.

---

## [1.36.0] — 2026-11-05

Per-device effort for mool-ops. No new dependencies, no migrations, no new
GitHub API calls. Nothing changes unless you run `mool device init`.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`

### Added
- **Device identity, opt-in** (#140): `mool device init [--label TEXT]`
  creates `~/.moolmesh/device.json` (permissions 600), which holds:
  - a random local secret;
  - your label;
  - a hash of the machine id.

  It is never created on its own. Keep it out of dotfile sync: a copy found on
  another machine is detected and refused until `mool device init --reset`.
  `mool device show [--org ORG]` prints the label and the per-organization
  ids, never the secret.
- **Effort export** (#140): `mool effort export --org ORG --timezone IANA
  --since … --until … --repo OWNER/NAME … | --repos-from FILE [--output FILE]`.
  - **One row per** repo, local day (in the organization's zone) and provider,
    with `sessions` and `touches`, for the listed repos only.
  - **Refusals:** with no list it refuses to export.
  - **Exclusions:** unlisted repos, excluded repos and folders with no remote
    do not appear in any form.
  - **Ids:** the repo key is its GitHub id. The device id differs per
    organization (an HMAC of the secret).
  - **Header:** carries `generated_at`, `data_through` and `stale`.
    Re-exporting a period replaces it.
  - **Contract:** `docs/schema/effort.v1.md`.
  - It is read-only.

---

## [1.35.0] — 2026-11-05

Two additions. No new dependencies, no migrations, no new GitHub API calls.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).
- To bring in earlier Antigravity desktop/IDE history, run `mool backfill`.
  The startup catch-up covers the usual window.

### Added
- **Per-contributor breakdown, opt-in** (#83). A new `[team]` section in
  `~/.moolmesh/config.toml`:
  - `per_contributor = true` (default `false`) breaks the portfolio's delivery
    down by GitHub login: merged PRs, closed and open issues, and PR lines when
    their stats are cached. It shows in `get_portfolio_production` (MCP),
    `/api/workspace/portfolio/production` and the daily and weekly digests, and
    the dashboard shows "per-person view active".
  - `contributor_aliases = { "old-login" = "login" }` is optional; several
    logins mapped to one alias are summed.
  - `bot_logins = [...]` is optional and adds to dependabot, `*[bot]` and
    `app/*`.

  A PR counts for its author. An issue counts for its first assignee who is
  not a bot, or its author if there is none. Bots never count as a person. It
  uses only data already cached in `github.db`. With the option off or absent,
  the output is byte-identical to before. The digests' LLM narrative never
  receives per-person data. Digests already cached keep their text until
  regenerated.
- **Antigravity desktop app and IDE** (#77): besides the CLI
  (`~/.gemini/antigravity-cli`), MoolMesh reads `~/.gemini/antigravity`, where
  Antigravity 2.0 (desktop) and the IDE keep the same format, read-only.
  - Sessions appear under the same `antigravity` provider, and each session's
    metadata says which surface it came from (`surface`).
  - A conversation found in both directories is ingested once; the CLI copy
    wins.
  - If you only use the CLI, nothing changes.

---

## [1.34.3] — 2026-11-05

Two fixes. No new dependencies, no migrations.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **Migrations left no trace** (#136): events.db never logged an applied
  migration, and the CLI and MCP servers do not configure logging, so a
  migration they applied appeared in no log. Every store now logs
  `Migration N applied: …`, and when the process applying it is not the
  daemon, the line still goes to `~/.moolmesh/hub.log`, tagged with its pid.
  Nothing is printed to the terminal.
- **Re-derivation retries and backups** (#130): if the one-time days-worked
  recalculation fails midway, its retries no longer take a new
  `workspace.db` backup each cycle. The first one, taken before anything was
  cleared, is kept and cannot be rotated out.

---

## [1.34.2] — 2026-11-05

Two fixes. No new dependencies. One additive workspace.db migration that only
schedules a one-time recalculation (with a backup first).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- On the next attribution cycle MoolMesh backs up `workspace.db`
  (`~/.moolmesh/backups/workspace-<date>.db`) and recalculates the edge clocks
  and days worked once; `daemon.log` shows `atribución: días activos
  recalculados — …`.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **The day before a restart stayed empty** (#131): after an outage, the
  daemon catches up just after midnight and stores the previous evening's
  events as live rows (each is under 12 h old). Live rows were dated by ingest
  time, so that evening counted on the restart day in the production strip
  and days worked. A live event now counts on its own time when it lies within
  the 12 h live window before its ingest; older replays of resumed sessions
  (#18) and future timestamps keep the ingest time. Existing data is
  re-derived once (workspace.db migration 7).
- **`mool export` was incomplete** (#132): `--format json` ignored `--output`
  (it printed to stdout and wrote no file), and both formats stopped silently
  at 500 events. The export now writes JSON to `--output` and includes every
  event. The MCP `get_session_events` keeps its paginated 500-event page.

---

## [1.34.1] — 2026-11-04

One fix to the active-branch view of v1.33.0. No new dependencies, no
migrations.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **Parallel tool results hidden** (#127): in 1.33.0–1.34.0, `mool export`
  and the MCP session events left out the results of all but one parallel
  tool call per turn in Claude (and Qwen) sessions, mistaking them for
  abandoned branches. Only Pi sessions, whose branches are real, are pruned
  now; other sessions are shown in stored order. No data was lost: the rows
  were always in `events.db`.

---

## [1.34.0] — 2026-11-04

No new dependencies. One additive events.db migration (no rows rewritten).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- events.db migration 10 adds a nullable `events.dir_extra`. Nothing existing
  is rewritten, so no backup is taken.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **Days worked in the rollup views** (#123): `get_portfolio`, the client
  tier and `mool workspace portfolio` report distinct sessions and distinct
  days worked in the window (from #114) next to the existing touch counts,
  which keep their meaning.
- **Qwen active branch** (#122): Qwen stores entry and parent ids, so
  `mool export` and the MCP session events show the active branch.

### Fixed
- **Per-directory extras** (#122): Codex and Pi mark the extra `tool_use`
  events they emit per additional directory, and call counts exclude them.
  Pi rows stored before the upgrade stay counted.

---

## [1.33.0] — 2026-11-04

Robustness and cleanup batch. No new dependencies. One additive events.db
migration (no rows rewritten).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- events.db migration 9 adds a nullable `events.parent_id`. Nothing existing
  is rewritten, so no backup is taken. Only sessions ingested after the
  upgrade carry it.
- The first rollup after the upgrade deletes orphan workspaces (no edges,
  touches, rollup rows, candidates or active days; never a registered repo).
  These rows are derived and come back if anything resolves to them again.
  `daemon.log` shows the count (`rollup: N workspace(s) huérfano(s)
  eliminados`).
- Numbers that change on purpose: tool-call counts no longer include the
  per-directory extras of multi-directory Codex calls, and "files" counters no
  longer count cwd-fallback edges (now reported as `cwd_edges`).
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **Active branch of tree sessions** (#67): Pi and Claude store each entry's
  parent (`events.parent_id`); `mool export` and the MCP session events show
  only the branch the user is on. Abandoned branches stay in the database and
  in every other view.
- **`mool mcp setup antigravity`** (#77, also `--target antigravity`): writes
  `~/.gemini/config/mcp_config.json` → `mcpServers.moolmesh`. Idempotent; a
  JSONC file or unexpected structure is never rewritten (the block to add by
  hand is printed instead).

### Fixed
- **Cloud placeholders in `.git` reads** (#52): the workspace resolver never
  opens a `.git` config, gitdir or commondir that is an online-only
  placeholder, so it never triggers a download.
- **`search_events` order** (#52): newest by event time (ISO or epoch), then
  live before historical; a backfill no longer pushes recent matches down.
- **Orphan workspaces** (#46): pruned at the end of each rollup, so
  `list_workspaces` stops listing them.
- **Codex attribution** (#47): the latest `turn_context.cwd` is the per-turn
  base; drive-letter and UNC paths attribute on any host; `world_state` and
  `token_usage_record` lines are recognized and ignored.
- **Read-surface counts** (#48): tool stats count calls, not directories;
  "files" excludes cwd-fallback edges.
- **Cleanups** (#49): the dashboard closes `workspace_store` on shutdown once
  its threads joined; the freshness line stops re-announcing itself to screen
  readers; a test no longer re-imports the conftest.
- **Docs** (#77): Pi row in the README agent tables.

---

## [1.32.0] — 2026-11-04

Days worked in the portfolio (#114, the second cause of #101). No new
dependencies. One additive workspace.db migration and a one-time
re-derivation (after a backup).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- On the first attribution cycle after the upgrade, MoolMesh backs up
  `workspace.db` (`~/.moolmesh/backups/workspace-<date>.db`) and makes one
  full read-only pass over `events.db` to record the local days each session
  worked on each project. `daemon.log` shows the count
  (`atribución: días activos recalculados — N aristas, M días`). If the backup
  fails nothing changes and it is retried on the next cycle. Changing
  `[user] timezone` later repeats this once.
- Expect more days lit in the production strip: a session resumed over
  several days now counts on each of them. `active_days` and per-day counts
  can go up; `sessions` (distinct sessions in the window) does not.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Changed
- **Days worked** (#114): the portfolio production strip (dashboard
  `/portfolio`, MCP `get_portfolio_production`) counts a session on every
  local day it had events on a project, not only on its latest event. Each
  day counts distinct sessions; range totals count distinct sessions, never
  the sum of the days. Sessions whose events are no longer in `events.db` are
  dated by their latest event, as before. The rollup touch counts
  (`get_portfolio`, client tier, `mool workspace portfolio`) are unchanged.

---

## [1.31.2] — 2026-11-04

One fix, a follow-up to #108. No new dependencies, no migrations.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- While a daemon is stopping, `~/.moolmesh/moolmesh.stopping` names its PID.
  It is removed when that process exits; a leftover one never blocks a start.

### Fixed
- **`daemon start` during a slow start** (#111): a `start` that found a live
  daemon not yet answering `/health` (for example, during a migration backup)
  treated it as shutting down, waited 30 s and failed with "still shutting
  down". It now waits for a starting daemon (with a one-time
  `starting (migrating databases?) …` notice past 10 s, up to 180 s) and
  answers "already running" once it serves. A daemon with a stop requested is
  waited out as before (#96).

---

## [1.31.1] — 2026-11-04

Two fixes found while validating 1.31.0 on macOS. No new dependencies, no
migrations.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Log lines from the event store, backups, backfill, watchers, the watcher
  supervisor and the MCP registry/server now reach `daemon.log` / `hub.log`,
  under `hub.<module>` instead of `moolmesh.<module>`. Only matters if you
  filter the log by that name.
- In 1.28.0–1.31.0 the counts of events.db migrations 6 and 8 were not logged
  (the migrations and their backups ran normally). To recount migration 8,
  read-only, against the backup it took just before it ran
  (`~/.moolmesh/backups/events-<date>.db`):
  ```sh
  sqlite3 -readonly ~/.moolmesh/events.db "SELECT version, datetime(applied_at,'unixepoch','localtime') FROM schema_migrations WHERE version IN (6,8);"
  B=~/.moolmesh/backups/events-YYYYMMDD-HHMMSS.db
  sqlite3 -readonly ~/.moolmesh/events.db "ATTACH 'file:$B?mode=ro' AS b; SELECT COUNT(*) FROM events e JOIN b.events o ON o.id = e.id WHERE o.historical = 0 AND e.historical = 1;"
  ```
  If the migration found no rows it took no backup (count 0); if the backup
  was already pruned there is no exact recount.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **Logs from `moolmesh.*` loggers were dropped** (#107): seven modules logged
  under a namespace the log setup did not cover, so their INFO lines (such as
  the migration counts) never reached the log. All modules now log under
  `hub.*`; a test guards against new loggers outside it.
- **False error on a slow start** (#108): `mool daemon start`/`restart`
  (launchd, systemd or no supervisor) failed after 15 s (10 s unsupervised)
  even when the new daemon was alive and busy with a migration backup. Now a
  live process past that window is waited for up to 180 s, with a one-time
  `starting (migrating databases?) …` notice; the command fails at once if the
  process exits.

---

## [1.31.0] — 2026-11-04

Versioned snapshot export (#82) and outage days dated correctly (#101). No new
dependencies. One events.db migration that rewrites rows (after a backup) and
a one-time re-derivation in workspace.db (after a backup).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- If the daemon was down at some point before v1.28.1, the events it caught up
  on when it came back were dated on the day it returned, and the portfolio
  showed the outage days empty. On the first start, MoolMesh backs up
  `events.db` (`~/.moolmesh/backups/events-<date>.db`) and marks as historical
  the events ingested more than 12 h after their own time. On the next
  attribution cycle it backs up `workspace.db` (`workspace-<date>.db`) and
  recomputes each session's activity day per project. `daemon.log` shows how
  many events (`migración 8: …`) and edges (`atribución: … aristas cambiaron de
  día`) moved. Nothing is lost or duplicated; if a backup fails the change is
  retried on the next start or cycle. Recent events and events with an
  unreadable time do not change.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **Versioned snapshot export** (#82): `mool snapshot export --repo OWNER/REPO
  --since D --until D [--output FILE] [--allow-incomplete]` and the MCP tool
  `get_snapshot` return the same deterministic JSON: local days, issues
  opened/closed, totals at the cut, merged PRs with their stats and closing
  references, and a freshness block. Contract in `docs/schema/snapshot.v1.md`
  (`schema_version` "1.0"). A range newer than the repo's last GitHub sync is
  refused (exit 3) unless `--allow-incomplete`, which marks it
  `freshness.complete = false`.

### Fixed
- **Outage days empty in the portfolio** (#101): events.db migration 8 applies
  the #62 ingest rule to live rows stored before it existed, and a one-time
  full attribution pass replaces each edge's activity clock so those sessions
  land on the days they happened.

---

## [1.30.0] — 2026-11-04

Board repos, remote-only repos and clients spanning several owners (#93, #94,
#95). No new dependencies. Two additive github.db migrations (7: `repos.kind`,
8: `repos.github_id`); nothing is rewritten.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Every existing repo stays `kind = "code"`; nothing changes until you use the
  new options.
- With a GitHub token, the daemon checks each registered repo's numeric id
  (one `GET /repos/{owner}/{repo}` per repo every 6 h, usually a free 304).
  When a repo was transferred or renamed it updates the same row **and
  rewrites `~/.moolmesh/config.toml`** with the new name (as `mool repo add`
  does: comments in that file are not kept).
- `kind = "remote"` and `kind = "board"` are unknown to older versions, which
  read them as `code`: do not downgrade with such repos registered.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **Board repos** (#93): `mool repo add --board owner/repo` (or `kind = "board"`
  in `[[repos]]`) for issues-only backlogs. No git; the GitHub issues sync
  keeps running. The portfolio shows `board · N open · M closed` instead of
  "0 delivered" and leaves boards out of the delivery ranking. New MCP tool
  `get_board_issues`: issues by label, assignee and age, with opened/closed
  counts per local day.
- **Remote-only repos** (#94): `mool repo add --remote OWNER/REPO` follows a
  code repo through the API alone (issues, PRs, PR stats; merged PRs count as
  delivery). `mool repo add --owner OWNER [--include GLOB ...] [--dry-run]
  [--limit N]` registers the repos of an organization or a personal account.
  Shown as "no clone" in the portfolio when they had GitHub activity in the
  window.
- **Identity by GitHub id** (#94): transfers and renames keep their history.
- **Owner aliases** (#95): `[workspace] client_owner_aliases = {"some-account" =
  "client"}` maps a whole owner to a client; new repos of that owner land
  there with no override.
- **Shared client registry** (#95): `[workspace] client_registry = "path"`, a
  read-only TOML several machines share so they group the same way.
- **Excluded repos** (#95): `exclude_owners` / `exclude_repos` are never read
  (no git, no GitHub calls, never registered, hidden from the portfolio, MCP
  and `/api/repos`). Data stored before the exclusion stays until
  `mool repo remove`.

---

## [1.29.1] — 2026-11-04

Daemon stop/start fix (#96). No new dependencies, no schema change.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- The first `restart`/`stop` after the upgrade still shuts down a daemon
  running the old code (~26 s); the command now waits for it instead of
  returning at once. Later stops take under a second.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **`stop` then `start` left the daemon down** (#96): `mool daemon stop` now
  returns only once the process has exited, on every path (LaunchAgent,
  systemd, Task Scheduler, unsupervised); after 30 s it reports "still
  shutting down (PID N)" and exits 1. A `start` that finds a daemon shutting
  down waits for it and then starts, instead of answering "already running".
- **Slow shutdown** (#96): the harvester and watcher loops wake on the stop
  event instead of sleeping out their 15-120 s interval, so shutdown drops
  from ~26 s to under a second.
- **Concurrent `stop` + `start`** (#96): the pidfile is removed only while it
  still names the stopped PID, and written atomically, so the new daemon is
  never left untracked.

---

## [1.29.0] — 2026-11-04

Per-PR stats (#80). No new dependencies. One additive schema migration
(github.db migration 6: two new tables; nothing is rewritten).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- With a GitHub token, the daemon stores additions, deletions, changed files
  and closed issues for every PR created or updated after the upgrade.
- PRs cached before the upgrade get stats with
  `mool repo backfill-pr-stats --all-registered` (200 PRs per run by default,
  `--limit N` to change it; rerun to continue).
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **Per-PR stats** (#80): `github_pr_stats` (+/-, changed files) and
  `github_pr_closing_refs` (closed issues qualified as `owner/repo#n`, so a PR
  closing an issue in another repo with the same number stays distinct). The
  issues poll fills them for new or updated PRs only: one batched GraphQL call
  per 25 PRs, at most 50 PRs per poll, none on a 304. A failed call leaves the
  PR without stats and the sync carries on.
- `mool repo backfill-pr-stats [path | --all-registered] [--limit N]`:
  resumable backfill for already-cached PRs.
- `/api/github/prs` adds `additions`, `deletions`, `changed_files` (null until
  fetched) and `closes`.

---

## [1.28.1] — 2026-11-04

Observation robustness (#52, #54, #62, #67). No new dependencies. One additive
schema migration (a new nullable column; nothing is rewritten).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- `~/.moolmesh/backups/` now prunes itself: the 5 newest `events-` and
  `workspace-` copies are kept. Copy aside any older backup you want to keep.
- Stored full text per event is capped at 256000 characters (head and tail
  kept), for new rows only. Change it with `[daemon] full_text_max_chars` in
  `~/.moolmesh/config.toml` (`0` = no cap).
- Empty `-wal` / `-shm` files left next to a provider's database by earlier
  versions are not removed (MoolMesh never writes in provider folders); you can
  delete them by hand while the provider is closed.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **Incremental reads load the whole session file** (#52): the Claude, Codex,
  Qwen and Pi parsers stream from the stored offset line by line.
- **Unbounded full text** (#52): `[daemon] full_text_max_chars` caps each event's
  stored full text, keeping head and tail.
- **Symlinked `~/.codex`** (#52): discovery compares real paths, so `exec`
  rollouts no longer land under `codex-sessions`.
- **Cloud placeholders in the live watcher** (#52): dataless files are skipped,
  as the backfill already did.
- **Leftover `-wal` / `-shm` files** (#54): a closed WAL provider database is read
  with `immutable=1` (only when no `-wal`/`-shm` exists), leaving its folder untouched.
- **Old provider data read live on the first run** (#62): any event older than
  the live window is stored as history at ingest, on every path, so a new
  install's first read of OpenCode or Cursor no longer floods the live feed.
- **Parallel identical events collapsed** (#67): a nullable `events.entry_id`
  (events.db migration 7) carries the provider's own entry id (Pi, Claude) and
  joins the fingerprint; existing rows keep theirs and are never duplicated.

### Added
- Backup retention in `~/.moolmesh/backups/` (#52).

## [1.28.0] — 2026-11-04

One definition of the **local day** for digests, the workspace rollup and the
portfolio, plus the delivered PRs and closed issues of a time window (#81).
OpenCode timestamps no longer depend on the machine's current UTC offset (#79).
No new dependencies. Two schema migrations, each preceded by a backup.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- **Backups taken automatically** in `~/.moolmesh/backups/`:
  - events.db migration 6 rewrites OpenCode session times stored as ms-epoch
    into ISO; `events-<date>.db` is copied first (only if there is something to
    rewrite).
  - The first rollup pass moves workspace days from UTC to the local day;
    `workspace-<date>.db` is copied first. Older filesystem history that only
    lives in the rollup keeps its original day.
- **OpenCode users:** event timestamps are now UTC, which changes every stored
  OpenCode fingerprint once. Run `mool backfill --reparse opencode` (a simulation
  that writes nothing), then `mool backfill --reparse opencode --yes` (events.db
  is backed up first). Until then OpenCode session times may mix offsets.
- Optional: set `[user] timezone = "America/New_York"` (any IANA name) in
  `~/.moolmesh/config.toml`; empty means the system zone. Digests already cached
  for a day keep their old numbers.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **`[user] timezone`** and one shared local-day definition (#81): daily and weekly
  digests, `/api/digest`, the workspace rollup and the portfolio production strip
  bucket on the same day, using the offset valid at each instant (DST-aware). A
  PR merged at 01:00 UTC lands on the previous day at UTC-6. Without tz data
  (some Windows installs) it falls back to the system zone.
- **Windowed outcome** (#81): `get_portfolio_production(days)` adds
  `merged_prs_window` and `closed_issues_window` next to the all-time totals. A
  closed issue with no closing date counts in the total, never in a window.

### Changed
- The workspace rollup buckets on the local day instead of the UTC day
  (workspace.db migration 4 records the zone; the move happens once, after a
  backup, and again only if `[user] timezone` changes).

### Fixed
- **OpenCode fingerprints changed with DST or a zone change** (#79): event
  timestamps are fixed-width UTC, so a reparse across a DST boundary is a no-op.
- **OpenCode session times stored as ms-epoch** (#79): `first_event_at` /
  `last_event_at` are ISO, so sorting and windowing sessions works for OpenCode;
  existing values are rewritten by events.db migration 6 after a backup.

## [1.27.2] — 2026-11-04

The daemon now comes back on its own after a reboot, and MoolMesh says when its
data is old instead of answering with frozen numbers (#76). No new dependencies.
One additive schema migration in `github.db` (a new column; nothing is rewritten).

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh --no-cache`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- **Run at login (recommended):** `mool daemon install` (preview with `--dry-run`).
  Run it from the pipx / uv tool install, not from a development virtualenv.
  - Linux: if it warns that linger is off, `loginctl enable-linger "$USER"` makes
    the daemon start at boot, before any login.
  - If you already wrote your own launchd plist or systemd unit with the same name,
    `install` refuses and shows a diff; `--force` replaces it after saving a backup.
  - Remove with `mool daemon uninstall` (it only removes what `install` created).
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **`mool daemon install` / `uninstall`** (#76): a LaunchAgent on macOS
  (`dev.moolmesh.daemon`), a systemd `--user` unit on Linux (`moolmesh.service`),
  a logon task on Windows (`MoolMesh`, with `pythonw.exe`). The supervised process
  always runs `daemon start --foreground` with the PATH of the install moment, so
  the GitHub sync keeps finding `gh`. Idempotent; `--host`, `--port`, `--dry-run`,
  `--force`.
- With the autostart installed, `mool daemon start|stop|restart` go through the
  supervisor, so a manual start never adds a second daemon. `mool daemon status`
  and `mool doctor` show the autostart; doctor flags an interpreter that no longer
  exists.
- **Stale-data flag, measured from the data** (#76):
  - `get_server_info` always carries `freshness` (`daemon_running`,
    `last_git_sync_at`, `last_github_sync_at`, `repos_stale`, `last_ingest_at`,
    `data_age_seconds`, `stale`). The portfolio tools (`get_portfolio_grouped`,
    `get_portfolio_production`) add it too, with a top-level `stale: true` when the
    daemon is down or the last git / GitHub API sync is older than
    `[daemon] stale_after_minutes` (default 60).
  - A banner on every dashboard page (also when a watcher is degraded), a
    freshness line in `mool doctor`, and `/api/freshness`.
  - `github.db` migration 5 adds `repos.last_github_sync_at`, written after each
    successful issues/PRs poll.

### Fixed
- **`daemon.log` grew without bound** (#76): past 10 MB it is rotated to
  `daemon.log.1`, at start and every 10 minutes. `MallocStackLogging*` variables
  are removed from the environment the daemon's children inherit (they filled a
  macOS log with libmalloc warnings).
- `mool daemon status` checks the port the daemon was registered with, not
  always 5200.

## [1.27.1] — 2026-10-15

OpenCode sessions no longer lose the agent's replies (#75), and the daemon no longer
flashes console windows on Windows (#78). No new dependencies, no schema migration.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- **OpenCode users:** recover what earlier versions stored without text:
  `mool backfill --reparse opencode` (a simulation that writes nothing), then
  `mool backfill --reparse opencode --yes` (events.db is backed up first).
  Sessions active in the last 10 minutes are skipped; run it again later for those.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Fixed
- **#75 — OpenCode replies, reasoning and tool details stored without text.**
  - OpenCode inserts a `part` row when a stream starts and fills it in place. The
    rowid cursor read parts before they finished, so most assistant, thinking and
    tool events were stored as `[text]` / `[reasoning]` / `[tool]` placeholders.
    A part is now emitted only when complete (`time.end` for text and reasoning,
    `completed`/`error` for tools); the cursor waits just before the first part
    still streaming. A part that never finishes is emitted after 10 minutes.
  - Any poll with more than 500 new parts skipped everything past the first 500
    (the cursor jumped to the table's global maximum). This hit the first start
    and every catch-up after the daemon was down. The cursor now advances one
    batch at a time.
  - OpenCode's file tools name their argument `filePath`, which was ignored, so
    read/edit/write events never carried a `file_path`. Paths are now kept whole
    (only shell commands keep an 80-character preview), which feeds workspace
    attribution.
- **#78 — console windows on Windows.** Under `pythonw.exe` every `git` call of the
  git harvester (and `gh auth token`) opened a console window that stole focus.
  They now run with `CREATE_NO_WINDOW`, and `git fetch` never prompts for
  credentials on a terminal (`GIT_TERMINAL_PROMPT=0`).

### Added
- `mool backfill --reparse opencode`: re-reads every session in `opencode.db`
  (also sessions that never reached events.db) and replaces its events atomically,
  one session at a time. Dry-run by default; `--yes` backs events.db up first; a
  second run changes nothing; a session that can't be read is left untouched.

## [1.27.0] — 2026-10-12

MoolMesh now observes **Antigravity CLI** (`agy`), Google's terminal agent (#74).
No new dependencies, no schema migration.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- To import your existing Antigravity CLI history: `mool backfill --provider antigravity`.
  On the first start only conversations modified in the last 12 h are picked up live.
- Restart open agent sessions so their MCP servers load the new code
  (`mool doctor` lists stale ones).

### Added
- **#74 — Antigravity CLI provider.**
  - Reads `~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript.jsonl`
    (honors `ANTIGRAVITY_APP_DATA_DIR`). The transcript is append-only. The parser
    is incremental and dedupes steps per conversation, because some transcripts
    repeat a whole conversation or write steps out of order. Gaps in step numbers
    are normal.
  - Session metadata (title, workspace, parent conversation) comes from
    `conversation_summaries.db`, opened read-only and filtered to the CLI's own rows
    (the index also lists the desktop app's conversations). If the index is locked,
    missing or of an unknown version, ingestion goes on with the transcripts alone.
  - Subagents are separate sessions linked to their parent.
  - File tools (`view_file`, `write_to_file`, `replace_file_content`, …) give
    absolute `file_path` values for workspace attribution. `run_command` is a shell
    tool, so its command never lands in `file_path`.
  - Per-conversation SQLite files (`conversations/*.db`, protobuf payloads) are
    never opened.
  - Registered everywhere: daemon (with watcher health), `mool backfill`, catch-up,
    CLI/MCP provider filters, and the dashboard (labelled, never color-only).
  - Not available yet: model, tokens, cost and git branch. Some steps carry token
    counts; mapping them is a follow-up.
- **Docs.** `docs/PROVIDERS.md` has an Antigravity section (paths, format, what is
  not read and why, format-stability risk). The README provider lists include
  Antigravity.

### Known limitations
- The transcript layout is internal, not a documented API, and `agy` ships several
  releases a week. Unknown step types and versions are skipped and logged once,
  never fatal.
- The Windows data directory is not documented upstream. MoolMesh uses
  `%USERPROFILE%\.gemini\antigravity-cli`, which is not yet verified.
- Identical system/tool-result steps in the same second can collapse into one event
  (about 1% on real data). The per-step ids are already generated for #67.

## [1.26.2] — 2026-10-11

Honest MCP servers. A MoolMesh MCP server lives as long as its agent session, so
after an upgrade it kept serving the old code without saying so (#70). It now
notices, and `mool doctor` lists the running servers. Plus install and setup
details (#72). No new dependencies, no schema migration.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- Restart open agent sessions (or their MCP servers) so they load the new code.
  Servers started by 1.26.1 or earlier can't report that they are stale and are
  not listed by `mool doctor`; only a restart replaces them.

### Added
- **#70 — stale MCP server detection.**
  - Each server remembers the version it started with and re-reads the installed
    version on every call, without restarting.
  - New MCP tool `get_server_info`: running vs. installed version, `stale`, start
    time, PID.
  - Dict-returning tools (`get_project_activity`, `get_session_detail`,
    `get_portfolio_grouped`, `get_portfolio_production`) add a `stale_server` key
    when the server is stale. List-returning tools keep their type. A warning is
    logged once per process. `mool query` is unchanged.
  - Servers register in `~/.moolmesh/run/mcp-<pid>.json` (written atomically,
    removed on normal exit). `mool doctor` has a new "MCP servers" section: it
    lists the live ones, flags the stale ones, and removes files of servers that
    exited. It never signals or kills a process, and it is informational, not a
    failed check.

### Fixed
- **#72 — install and setup details.**
  - `mool mcp setup --install-deps` exits with status 1 when the install can't run
    or fails (it used to exit 0).
  - `mool repo add --all` and `mool repo sync --all` on a single repo now print why
    GitHub failed (404/401/403/429), with the same wording as
    `--all-registered`. The exit code stays 0; the repo is left in partial history
    and a rerun resumes.
  - MCP client configs (Claude Desktop, Cursor, OpenCode, Codex, `~/.claude.json`)
    are read and written as UTF-8. A config that can't be read or parsed is left
    untouched: setup prints the block to add by hand and exits with status 1.
  - `parse_github_remote` keeps accepting `github.com/owner/repo` without a scheme
    and `www.github.com`, on purpose; now documented and covered by tests.

### Docs
- README (en/es): restart agent sessions after upgrading; `mool doctor` lists
  stale MCP servers from 1.26.2 on. README.es gains an "Actualizar" section.

## [1.26.1] — 2026-10-11

Install fixes. `mool mcp setup --dry-run` could delete an existing Claude Code
registration of MoolMesh (#71). `uv tool` installs couldn't install the optional `mcp`
dependency (#41). Some GitHub remotes couldn't be registered (#69). No new
dependencies, no schema migration.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - uv: `uv tool upgrade moolmesh`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
- If an earlier `mool mcp setup` left Claude Code without the `moolmesh` server
  (`claude mcp list` doesn't show it), run `mool mcp setup` again.
- MCP servers that agent sessions already started keep running the old code until
  you restart those sessions (#70).

### Fixed
- **#71 — `mool mcp setup` (Claude Code target).**
  - `--dry-run` now only reads state and prints the commands it would run. It never
    runs `claude mcp remove` or `claude mcp add`.
  - The registration passes `--` before the server command. Without it, current
    Claude Code CLIs read `-m` as their own option and reject the command.
  - If the add fails after the old registration was removed, the command now says
    so in red, prints the exact manual command, and exits with status 1.
- **#41 — `uv tool` installs.** `mool mcp setup` detects a `uv tool` environment (by
  its `uv-receipt.toml`, or by `uv tool dir`). The install hint and `--install-deps`
  use `uv pip install --python <python> "mcp>=1.2.0,<2"`, because those environments
  have no pip. In a venv without pip, `--install-deps` explains why it can't install
  instead of failing. Every install hint now uses the same bounded spec,
  `mcp>=1.2.0,<2`, including `pipx inject`.
- **#69 — GitHub remotes.**
  - `mool repo add` now accepts remotes with a trailing slash (`…/repo/`, `…/repo.git/`),
    a dot in the repo name (`owner/my.repo`), or the host in uppercase.
  - Hosts that only contain `github.com` in their name are no longer taken as
    GitHub (`notgithub.com/…`, `evil.com/github.com/…`).
  - Remotes that already worked give the same `owner/repo` as before.
- **#69 — full sync errors.** `mool repo sync --all-registered --all` now says why the
  GitHub part of a repo failed: 404 (repo not found or not visible to the token),
  401 (token invalid or expired), 403 or 429 (no access or rate limit). The local git
  history is still ingested, and the repo stays partial until a later run completes it.

### Docs
- README (English and Spanish): `uv tool` case and the bounded `mcp` spec in the MCP
  setup section.

## [1.26.0] — 2026-10-08

"Team & order": the remaining decisions from the portfolio audit (#36). The portfolio
now tells when a project moves only because of other people's commits, folds
structural noise without hiding it, and lets you order your own tree with local
config. Plus full git/GitHub history on demand (#59). No new dependencies.

### Upgrade notes
- Upgrade and restart as usual:
  - `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or
    `python -m pip install --upgrade --no-cache-dir moolmesh`);
  - then `mool daemon restart`.
- **All new behavior is opt-in through `~/.moolmesh/config.toml`** (see the README).
  With an empty config, only the generic rules below apply.
- Config changes are picked up on the daemon's next classification refresh (up to
  1 h), or immediately with `mool workspace classify`.
- When adding keys, merge them into the existing `[workspace]` and `[user]` tables;
  don't add a second `[workspace]` header. Note that `mool repo add` rewrites
  `config.toml` in canonical form, so comments are not preserved.
- To ingest the full history of your registered repos once:
  `mool repo sync --all-registered --all`. The GitHub part requires a token.

### Added
- **Team-activity mark (#36, decision 1A).** `[user] emails = [...]`. When a
  project's hot state (activo/enfriándose) is sustained only by commits from other
  people, the state chip reads "· equipo". Local sessions and filesystem touches
  always count as yours. Nothing per person is exposed anywhere; the team dimension
  stays latent.
- **Order by config (#36 decisions 3/4/5, #64 part 2)**, all in `[workspace]`,
  empty by default, read layer only:
  - `project_aliases`: fold a moved or renamed folder, a duplicate, or a container
    path such as `/app` into the canonical project (history, state, outcome).
    Missing targets only warn.
  - `reference_containers`: folders of cloned/reference repos go to a
    "Contenedores / referencia" section and no longer make their parent "activo".
  - `temporary_containers`: their direct children go to a folded "Temporal"
    section that keeps state and history.
- **Client ladder rung (decision 4d).** A folder without git whose child repos
  belong, by strict majority, to one known org is attributed to that client.
  `client_overrides` still wins over everything.
- **`mool repo sync --all-registered [--all | --days N]`** syncs every registered
  repo in one go. It is resumable, keeps going when a repo fails, prints a summary,
  and exits ≠ 0 on errors. `--all` now also pages GitHub issues/PRs without the
  1,000-item cap (#59).

### Changed
- **Registered repos with no activity** are folded into "registrados sin actividad
  (N)" per client and don't count in client KPIs. A GitHub remote that isn't
  registered shows **"no medido"**, distinct from "sin repo" and from "0 entregado"
  (#60).
- **Outcome is labeled "desde <fecha>"** instead of "all-time" when a repo's
  history isn't fully ingested (tracked with an additive `repos.history_complete`
  flag) (#59).
- **More generic system roots are "unclassified"** (`/usr/**`, `/var/**`,
  `~/Library/**`), and `Proyectos` and `work` are treated as generic container
  names like `Projects` (a project at `~/work/<name>` is labeled `<name>`).
- **Neutral example data (#68):** tests, docstrings and docs no longer use
  realistic org or folder names. An opt-in test guard checks the tracked tree
  against a local denylist file (`MOOLMESH_PRIVACY_DENYLIST`) that never lives in
  the repo.
- Nodes whose folder no longer exists on disk are marked as such (informative).

### Known follow-ups
"Mi actividad %" (decision 1B); propagating the team mark to client chips.

---

## [1.25.0] — 2026-10-08

MoolMesh now observes the **Pi** coding agent (#66), with a tested template for
adding providers. Also: container-internal paths no longer pose as projects (#64),
a documented upgrade path that avoids pip's cache (#63), and `mool daemon status`
honors `hide_project_names`. No new dependencies, no schema migration.

### Upgrade notes
- Upgrade and restart as usual (see the new README "Updating" section):
  `pipx upgrade moolmesh --pip-args=--no-cache-dir` (or
  `python -m pip install --upgrade --no-cache-dir moolmesh`), then
  `mool daemon restart`.
- To import your existing Pi history: `mool backfill --provider pi`. Sessions
  modified in the last 12 h are picked up live.

### Added
- **#66 — Pi provider.** Reads `~/.pi/agent/sessions/**.jsonl`; honors
  `PI_CODING_AGENT_DIR`, and on Windows reads `%USERPROFILE%\.pi\agent\sessions`.
  The parser is incremental and tree-aware: every entry is ingested once (deduped by
  id) across all branches, the parent id is kept, and the active leaf is recorded.
  - `read` / `edit` / `write` paths become absolute, untruncated file paths for
    workspace attribution.
  - `bash` is a shell tool, so its command never lands in `file_path`.
  - Tokens map to the common schema, with cache read/write; per-message `cost` is
    kept.
  - Pi is registered everywhere: daemon (with watcher health), `mool backfill`,
    catch-up, CLI/MCP provider filters, and the dashboard (never color-only).
- **Provider template.** `docs/PROVIDERS.md` is a checklist for adding a provider,
  built from the Pi implementation. A **provider contract test** checks every
  provider's fixture for the minimum event fields, absolute-or-null `file_path`, and
  no shell command in `file_path`.
- **#63 — README "Updating" section** with `--no-cache-dir` for pip/pipx (pip's
  cached index can hide a fresh release) and the daemon restart.

### Changed
- **Shell commands are never stored as `file_path`**, for any provider. Claude,
  Codex and Qwen used to keep a shortened command there. The command still lives in
  the event summary, and fingerprints are unchanged. This removes commands from
  "hot files" views and from attribution (completes #58).
- **#64 (part 1) — container-internal roots** (`/app`, `/workspace`,
  `/workspaces/*`, `/usr/src/app`, `/code`, `/src`, `/project`) that don't exist on
  the host are now "unclassified · contenedor (ruta interna)": still visible, no
  longer a project. Mapping them to the real project with config aliases comes in a
  later release.

### Fixed
- `mool daemon status` listed registered repo names even with
  `hide_project_names = true`; it now masks them.
- `mool discover --provider cursor` raised `KeyError`.

### Known follow-ups
EventStore fingerprint can collapse parallel tool results with identical summary
and timestamp; Pi's active-branch linearization isn't yet wired into export and
detail (#67).

---

## [1.24.1] — 2026-10-08

Urgent hotfix (#65). A new Codex session format (sub-agent sessions, codex-cli
0.161+) could crash a write and leave the shared database connection mid-transaction.
That **silently killed the Codex and OpenCode watchers** while `/health` kept saying
"healthy". Watchers can no longer die, and their health is now visible. No new
dependencies, no schema migration.

### Upgrade notes
- Upgrade, then restart the daemon:
  - pipx: `pipx upgrade moolmesh --pip-args=--no-cache-dir`
  - pip: `python -m pip install --upgrade --no-cache-dir moolmesh`
  - then `mool daemon restart`
  `--no-cache-dir` avoids pip's cached package index, which can hide a release for
  a while right after it's published (#63).
- **Nothing is lost.** Watchers resume from their saved offsets, and the catch-up
  (v1.23) ingests session files that left the 12 h live window while a watcher was
  down. To be sure, run `mool backfill` once after the restart. It is idempotent.

### Fixed
- **#65 — Codex sub-agent sessions crashed ingestion.** Their `session_meta.source`
  is an object, not a string. `source` is now stored as a stable short string
  (`subagent:thread_spawn`), and any non-scalar value bound for a scalar column is
  coerced at the parser **and** at the store. The sub-agent's parent is recorded
  (session metadata plus a `subagent` session link), so `get_session_chain` returns
  the parent. A sub-agent rollout that replays its parent's metadata no longer
  attributes the child's events to the parent.
- **#65 — a failed write poisoned the shared connection.** Every EventStore write
  now rolls back on error, so the connection is never left mid-transaction.
- **#65 / #52 — a watcher thread could die silently.**
  - Per-file errors are caught, logged once per file and error type, and retried
    next cycle.
  - A file that fails 5 times in a row is quarantined with a backoff, and reported.
  - The harvest loop survives any exception.
  - A thread that dies anyway is restarted by an internal supervisor.

### Added
- **Watcher health.** `/health` gains an additive `watchers` block per provider:
  `alive`, `last_cycle_at`, `last_error` (exception type only) and
  `quarantined_files`. The status becomes **`degraded`** when an enabled watcher is
  dead or stalled, and stays `healthy` otherwise.
- `mool daemon status` shows one line per watcher and exits **1** when the daemon is
  degraded. `--json` includes the block.

---

## [1.24.0] — 2026-10-05

"Honest portfolio": the fixes that came out of the portfolio data audit (#36).
Noise folders stop counting as projects, each project is dated by its own
activity, totals and state follow the same rule, shell commands no longer mint
folders, and old OpenCode sessions stop counting as install-day activity. No new
dependencies; `events.db` is still only read by the workspace layer.

### Upgrade notes
- **Numbers will drop, and that is the point.** Measured on a real history:
  - the grouped portfolio went from 182 to 165 projects, and "activo" from 16 to 12;
  - the 30-day production view went from 61 projects (14 "activo") to 36 (10).
  The removed projects were temp/system folders, an app bundle and projects kept
  "active" by a long session that touched them weeks ago.
- **Automatic re-derive.** A `workspace.db` migration resets the attribution
  cursor once. The daemon's first cycle after the upgrade runs a full pass (~2.5 s
  on a large history) that fills the new per-edge clock and drops shell-only
  edges. No manual command is needed.

### Fixed
- **#56 — a session's clock was applied to every project it touched.** Each
  attribution edge now keeps its own activity clock (`path_attributions.activity_ts`,
  additive). It uses the same rule as #53: the ingest time for live rows, the event
  time for imported ones, and it only moves forward. Derived state and the
  production view read it, so a project is "activo" only if **it** had recent
  work, and a session counts on a project on the days of its edges with that
  project.
- **#57 — node totals excluded nested children while the state included them.**
  Totals now include a project's nested sub-folders and materials, counting
  distinct sessions. No more nodes showing a state with 0/0 activity.
- **#58 — shell commands became folders.** Shell tools store the **command** in
  `file_path` (Claude `Bash`, OpenCode `bash`, Qwen `run_shell_command`, Codex
  `shell`/`exec_command`). Attribution now ignores `file_path` for those tools,
  matched by tool name, never by text pattern. Existing shell-only edges are removed
  on the full pass; edges also backed by a real file event are kept.
- **#61 — old OpenCode sessions dated to the install day.** An `events.db`
  migration marks as historical the OpenCode rows ingested live on the provider's
  first ingest day whose event time is earlier, so they're dated by their real
  event time.
- **#36 — temp/system folders and app bundles counted as projects.**
  - `/var/folders/**`, `/private/var/**`, `/tmp/**` and `/private/tmp/**` (except
    Claude scratchpads, which still collapse onto their project) are now
    "unclassified".
  - So are app bundles (`*.app/Contents`, `/Applications/**`).
  - They stay visible in the "sin clasificar" section.

### Known follow-ups
Orphan workspaces left by removed edges (#46); generalize historical marking for
any first live read of old data (#62); registered repos with no activity (#60);
14-day git history on `repo add` (#59).

---

## [1.23.3] — 2026-10-04

Daemon reliability: `mool daemon start` / `restart` / `mool dashboard` now report
failures honestly, so supervised installs (systemd) can revive a dead dashboard
(#55). Also fixes `mool daemon status` killing the daemon on Windows. No new
dependencies.

### Upgrade notes
- **systemd users:** use `Restart=always` (+ `RestartSec=5`) in the unit (README
  updated). Per `systemd.service(5)`, `SIGTERM` is a *clean* exit, so with
  `Restart=on-failure` a dashboard terminated from outside is never revived.
  `systemctl --user stop moolmesh` still stops it for good. Under systemd, prefer
  `systemctl --user stop/restart moolmesh` over `mool daemon stop/restart`
  (MoolMesh now warns).
- **Port behavior changed:** a port passed with `--port`, a supervised or
  `--foreground` run, and the background daemon are **fixed**. If the port is
  taken, the command fails with exit 1 instead of silently moving to the next
  port. Only interactive `mool dashboard` without `--port` still tries the next
  ports, and it says which one it used.

### Fixed
- **#55 — exit code 0 when the dashboard did not start.** "No free port" and
  "MoolMesh already running on this port" now exit **1** with a clear message,
  instead of `return` (0).
- **#55 — background start/restart claimed success.**
  - The parent now waits up to 10 s until the child answers `GET /health` with
    its own PID (passed back through a pipe; `/health` gains an additive `pid`
    field). Only then does it print "started"/"restarted".
  - If the child dies or the window expires, it exits 1, shows the tail of
    `daemon.log`, and stops a child that never became healthy.
- **#55 — supervised messages.** `daemon started (PID …)` is no longer printed
  after the server has already stopped.
- **`mool daemon status` killed the daemon on Windows.** The liveness check used
  `os.kill(pid, 0)`, which on Windows calls `TerminateProcess`. Liveness now uses a
  non-signalling probe on every platform (`OpenProcess` + `GetExitCodeProcess` on
  Windows).

### Added
- `mool daemon start|restart --foreground`: stay in the foreground without relying
  on systemd environment detection.

---

## [1.23.2] — 2026-09-26

Two Observe fixes: session files that start with the same bytes no longer share one
read offset, so their lost events can be recovered (#50); and MoolMesh now opens
other tools' databases (Codex, OpenCode, Cursor) strictly read-only (#51). No new
dependencies.

### Upgrade notes
- **Restart the daemon right after upgrading, before any other `mool` command:**
  `pipx upgrade moolmesh` (or pip), then `mool daemon restart`. A migration
  (`file_registry` gets a composite key) runs the first time new code opens
  events.db. A daemon still running the **old** code after that can no longer save
  file offsets, and its watcher thread stops. `mool daemon restart` stops the old
  daemon before the new one opens the database, so it is safe.
- **Then run `mool backfill` once.** It re-reads files whose offset was shared with
  another file and inserts only the missing events. Measured on a real history: 809
  events recovered from 2 pairs of colliding Claude files. A second run is a no-op.
- When Codex (or Cursor) is **not** running, SQLite's read-only mode may leave an
  empty `-wal` and a small `-shm` file next to that tool's database. That's
  expected and harmless. The previous read-write connection removed them, but
  checkpointed the tool's database, which is a real write.

### Fixed
- **#50 — files sharing their first KB shared one offset (silent data loss).**
  `file_registry` is now keyed by `(fingerprint, file_path)` (migration 4 rebuilds
  the table in one transaction and keeps every row and offset). Offset lookup:
  - an exact match returns its offset;
  - the same fingerprint whose old path no longer exists is a **rename** and
    keeps its offset;
  - the same fingerprint whose path still exists is a **collision**: the new file
    starts at 0.
  - `mool backfill` re-reads collided files from the start once (event
    fingerprints dedupe) and reports "recuperados por colisión".
  - SQLite-backed sources (OpenCode, Cursor), whose file header changes on every
    write, now use a stable `<provider>:<path>` key and resume from their last
    rowid, instead of re-reading the whole database after each daemon restart.
- **#51 — provider databases were opened read-write.** Codex `state_5.sqlite` and
  the OpenCode database (discovery + parser) were opened with a plain
  `sqlite3.connect()`. Every provider database is now opened through one helper
  with a `mode=ro` URI. If a read-only open fails, that read is logged and skipped:
  it never falls back to read-write and never uses `immutable=1`.

---

## [1.23.1] — 2026-09-26

Fixes a v1.23.0 regression: after `mool backfill`, imported history made old projects
look "activo" and piled old sessions onto the import day in the production chart
(#53). No new dependencies and no schema changes.

### Fixed
- **#53 — imported history was dated by import time.** Derived project state and
  the production view dated each session by `MAX(events.created_at)`, the ingest
  epoch. Rows inserted by `mool backfill`, the daemon catch-up or `--reparse codex`
  carry the import time there, so every backfilled session looked like it
  happened today. A single shared per-session activity clock now takes the ingest
  epoch for **live** rows (unchanged, still robust for resumed sessions, #18) and
  the parsed **event time** for **historical** rows.
  - The clock is used by derived state, the production view and
    `get_session_detail.last_activity_at` (also in `mool export` JSON).
  - Measured on a real history right after a backfill: projects marked "activo"
    went from 96 to 14 (all with real activity in the last 3 days), and the
    import-day spike in the production chart went from 563 sessions to 11.
  - No action needed: the fix applies as soon as the daemon runs the new version.

---

## [1.23.0] — 2026-09-26

MoolMesh can now ingest your **whole** session history (#45). Until now, the Claude,
Codex and Qwen watchers only read files modified in the last 12 h, and
`mool backfill` did nothing, so anything older than the install, or from while the
daemon was down, was never seen. OpenCode and Cursor were not affected, since they
read a whole SQLite database. No new dependencies; the live hot path and SSE are
unchanged.

### Upgrade notes
- **Run `mool backfill` once** to import history (`--dry-run` first to see what it
  would do). It's resumable (Ctrl-C and re-run continues), idempotent, and only
  touches files **older than the daemon's 12 h live window**, so it can run while the
  daemon is up. The daemon then attributes the new rows to workspaces on its own,
  dated by their real event time (v1.21), so the portfolio extends back in time.
  Measured on a real history: Claude 402 → 747 sessions, Qwen 0 → 61, Codex 27 → 66.
  Most Codex rollout files are internal zero-token exec threads, filtered by design.
  events.db grew from ~199 MB to ~314 MB.
- **Optional: `mool backfill --reparse codex --yes`** re-ingests Codex sessions
  stored before v1.21 with the current parser, so they gain file-level workspace
  attribution. Measured: sessions with an absolute file path went from 0 to 14. It
  simulates unless `--yes` is given, and it writes a full backup of events.db to
  `~/.moolmesh/backups/` before the first deletion. The backup is not removed
  automatically; delete it once you're happy.

### Added
- **#45 — `mool backfill` (real).** `mool backfill [--provider claude|codex|qwen|all]
  [--since YYYY-MM-DD] [--dry-run] [--limit N] [--verbose]` runs the same
  parse/store path as the live watchers, in 500-event transactions, with offsets
  saved so a cut resumes cleanly. It prints a per-provider summary: seen /
  processed / up to date / in the live window / skipped (cloud, error, empty) /
  events / sessions.
- **#45 — daemon catch-up.** A new `watcher_state` table records each watcher's
  last cycle. After a downtime longer than the live window, the daemon drains the
  files modified in between (capped at 30 days) in small batches on the watcher
  thread, without pushing that history to SSE.
- **#45 — `mool backfill --reparse codex`.** A per-session transaction deletes
  that session's Codex events (and their full text) and re-ingests the rollout from
  offset 0. It requires `--yes`, backs up first, and a group that fails rolls back.
- **#45 — cloud-only placeholder detection.** A file or directory that is only in
  the cloud is skipped and reported without opening it, so no download is
  triggered. That covers macOS `SF_DATALESS` (iCloud Drive / FileProvider sync
  apps), Windows recall/offline attributes, and legacy `.icloud` stubs.

### Fixed
- **Backfilled history no longer shows up as "recent".** Rows from non-live paths
  (backfill, catch-up, re-parse) are marked `events.historical = 1` (additive
  migration, with a partial index). The recent feed (`/api/recent`), startup
  stats, the SSE replay on reconnect, MCP `get_recent_events` and
  `mool query events` only show live rows. Analytics and per-session views still
  include history. Existing rows are all live (0).
- Sessions ingested in one pass now get correct `event_count` / `last_event_at`.

### Known follow-ups
Fingerprint collision loses events for files sharing their first KB (#50, high);
discovery opens provider databases read-write (#51); live-watcher robustness,
whole-file reads, a full-text size cap, symlinked `~/.codex`, cloud detection on
live paths, backup pruning, and MCP `search_events` ordering (#52).

---

## [1.22.0] — 2026-09-26

`/portfolio` now shows how fresh it is (#43), and the test suite can no longer touch
a developer's real `~/.moolmesh` (#44). No new dependencies and no schema changes.

### Added
- **#43 — portfolio freshness indicator.** A status line next to the folder-monitoring
  card: "Portfolio actualizado hace X". It turns into a warning when the last
  attribution cycle is older than 2× the interval (+60 s grace), when the last cycle
  failed (error type only, with a pointer to `~/.moolmesh/hub.log`), or when
  `auto_attribution` is on in the config but the daemon wasn't restarted. It also
  explains how to turn it on when disabled, and shows "Primera actualización en
  curso…" before the first cycle. It re-fetches only `/api/workspace/monitoring`
  every 60 s (no SSE, no portfolio reload). Every state uses dot + text, never color
  alone, and shows no names or paths.
  - `/api/workspace/monitoring` adds `attribution_interval_s` (additive).

### Fixed
- **#44 — the test suite touched the real `~/.moolmesh`.** Several modules derive
  their store paths at import time, and the server tests built `DashboardServer()`
  against the real home, so a suite run could open and **migrate** the developer's
  live databases. `tests/conftest.py` now points `HOME` / `USERPROFILE` at a throwaway
  directory before the package is imported, and a session guard aborts the run if
  any store, config or log path escapes it. Tests that read real data on purpose are
  opt-in (`MOOLMESH_REAL_DATA_TESTS=1`) and open the databases read-only.
- **#44 — `WorkspaceWatcher` is now stopped on dashboard shutdown**, with a bounded
  join before the stores close, so an in-flight scan isn't cut mid-write.

---

## [1.21.0] — 2026-09-26

Codex work now shows up in the portfolio (#40), and session activity is dated by
when it happened, not by when it was attributed (#42). They ship together so the
history is re-derived once, with correct dates. No new dependencies; `events.db`
is still only read.

### Upgrade notes
- **Automatic re-derive.** A `workspace.db` migration resets the attribution cursor
  once. On its first cycle after the upgrade (~30 s after start), the daemon runs a
  full attribution pass (about 1 s on a large history) that dates every session edge
  by its real event time. No manual `mool workspace backfill` is needed.
- **Numbers change.** The cwd fallback attributes sessions that never edited a file,
  such as conversational sessions in a project folder. Measured on a real history:
  OpenCode went from 140 to 400 attributed sessions and Claude from 336 to 389. The
  old spike on the first-backfill day spreads back over the real days (6540 of 7131
  edges on one day → 178 distinct days).
- **If the portfolio still shows a spike on an old backfill day** (the migration ran
  under an older daemon, e.g. from a test run against the real `~/.moolmesh`), run
  `mool workspace backfill` once.
- Codex events stored before this version keep their old fields. They're covered by
  the cwd fallback, and re-parsing them is tracked in #45.

### Added
- **#40 — Codex attribution.**
  - The Codex parser now reads `custom_tool_call` records (`exec` JavaScript that
    drives `tools.apply_patch` / `tools.exec_command`, and raw `apply_patch`).
    Touched files are extracted from patch headers by regex (JavaScript is never
    evaluated), resolved against the call's `workdir`, and stored untruncated. A
    command's `workdir` becomes that event's cwd. A call that patches several
    directories emits one extra event per additional directory.
  - **cwd fallback (every provider).** A session with no absolute file path is
    attributed to each working directory it used (`path_attributions.via = 'cwd'`,
    skipping `~` and `/`). Those edges are removed as soon as the session gets a
    real file edge.

### Fixed
- **#42 — rollup dated sessions by attribution time.** `path_attributions` gains
  `event_ts`: the earliest underlying event, parsed across the mixed timestamp
  formats (`…Z`, `-06:00` offsets) to a fixed-format UTC ISO string, falling back
  to the ingest time. The rollup buckets session activity by that UTC day
  (consistent with git, #23). It only ever moves earlier on later passes.
- **Codex session context was shared across files.** One parser tails every
  rollout, so text read after a daemon restart could get an empty or foreign
  session id and cwd (59 events had an empty `session_id`). The context is now per
  file and re-seeded when resuming mid-file.
- **Session counts in the rollup are reconciled.** `session_touches` is recomputed
  from the attribution edges on every rollup, zeroing days with no edge left. This
  removes an existing double count, and the durable fs/git history is never
  touched.
- Delivery candidates ignore cwd edges when computing file-extension signals.

### Known follow-ups
Orphan workspaces (#46); precision items such as `turn_context.cwd` and drive-letter
paths (#47); tool-stats and "files" counters with the new edges (#48); temp and
repo-container folders to classify as noise (#36); historical ingestion and a
Codex re-parse (#45); test isolation from the real `~/.moolmesh` (#44).

---

## [1.20.0] — 2026-09-23

The portfolio now stays current on its own. The daemon attributes new sessions to
workspaces incrementally and refreshes the derived portfolio tables, so
`/portfolio` no longer drifts stale until someone runs `mool workspace backfill` by
hand (#39). No new dependencies; `events.db` is still only read (`mode=ro`).

### Added
- **#39 — scheduled workspace attribution.** A new background `WorkspaceAttributor`
  in the daemon/dashboard runs every 5 min (first pass 30 s after startup):
  - **Incremental pass** over `events.id > cursor`. The cursor lives in a new
    additive `attribution_cursors` table in `workspace.db`. `MAX(id)` is read first
    and bounds the pass, and the cursor advances only after the attribution commits
    succeed, so a row inserted mid-pass or a failed cycle is re-read, never skipped.
    If `events.db` was reset (`MAX(id) < cursor`), attribution restarts from 0.
  - **Portfolio refresh** (rollup → delivery candidates → classification) when the
    pass attributed something, or at least hourly, since the rollup also folds
    filesystem touches and git commits. A failed refresh is retried next cycle.
  - **Toggle:** `[workspace] auto_attribution` (default `true`), independent of
    `filesystem_monitoring`, which still gates only the folder watcher.
  - **Freshness is visible:** `/api/workspace/monitoring` adds `auto_attribution`,
    `attribution_active`, `last_attribution_at` and `last_attribution_error` (the
    exception type only; full detail goes to `hub.log`, so no paths leak past
    `hide_project_names`).

### Changed
- `mool workspace backfill` is still a full pass, and now also sets the attribution
  cursor. It remains the manual reset path.
- Disk I/O (`.git` lookups, directory walks) in attribution, rollup, the git-outcome
  read and classification now runs **outside** the store lock and outside any open
  transaction. Writes are short, chunked commits. This matters on cloud-offloaded
  folders, where a slow `stat` could otherwise block the watcher and portfolio
  reads that share the store.
- Classification and delivery candidates are each written in a single transaction,
  with rollback on error, so the dashboard never reads a half-rebuilt table while
  the daemon refreshes.

---

## [1.19.1] — 2026-09-23

Fix for `mool mcp setup`, which generated a server command that could not start.
No new features, no new dependencies (`mcp` stays optional).

### Fixed
- **#38 — `mool mcp setup` generated a broken command.** When `uv` was on PATH the
  generated server command was `uv run <abs>/hub/mcp_server.py`. That runs the loose
  script in an ephemeral env without the `hub` package, so it failed with
  `No module named 'hub'`, and MCP clients showed the server as `CONNECTION_CLOSED`.
  Every target (claude-code, claude-desktop, cursor, qwen, opencode, codex, json) now
  gets `[sys.executable, "-m", "hub.mcp_server"]`, the same pattern the daemon uses.
  The `import mcp` check always runs against that interpreter.
  **If you configured MCP with an earlier version, re-run `mool mcp setup`.** For
  Codex, an existing `[mcp_servers.moolmesh]` entry is not rewritten: update it by
  hand with the block that `mool mcp setup codex` prints.
- **Misleading mcp-unavailable message.** The server's error no longer recommends
  `uv run hub/mcp_server.py`. It now points to `mool mcp setup --install-deps` /
  `pipx inject moolmesh "mcp>=1.2.0,<2"`, and both variants (not installed /
  incompatible version) are in English.
- **Invalid Codex TOML on Windows.** `mool mcp setup codex` wrote interpreter paths
  like `C:\Users\…\python.exe` unescaped inside TOML basic strings (invalid `\U`
  escapes). Values are now properly escaped, and the dry-run output is valid TOML too.
- The Windows-incorrect `sys.prefix/bin/python` interpreter detection is replaced by
  `sys.executable`.
- README (en/es) manual MCP configuration now documents the module form.

### Tests
- Per-target assertions of the module form, a `python -m hub.mcp_server` smoke test,
  and `tomllib` round-trips for Windows and POSIX Codex entries.
- The 2 end-to-end MCP tests boot the server via `python -m hub.mcp_server` instead
  of `uv run`. They still skip when `mcp` isn't importable (CI).

---

## [1.19.0] — 2026-09-20

Part B of the `/portfolio` UX redesign (#37): the "new space" on top of the
now-clean Part-A layout — a KPI tile row and hand-rolled charts. **Presentation
only** — the resolver / derived-state / outcome computation (#27/#28/#29), the SSE
schema (read-on-load), and `hide_project_names` masking are all untouched. No new
dependencies (zero-dep: every chart is inline hand-rolled SVG/`<div>`, no chart
library or CDN).

### Added
- **#37 — portfolio KPIs + charts (Part B).**
  - **KPI tile row** — headline numbers over the list: proyectos activos, PR
    mergeados (labeled **all-time**, since outcome counts are all-time totals — not
    windowed like the effort columns), entregados, estancados, clientes activos.
    No series color (number + label + a status-colored top accent).
  - **State distribution** — a single stacked bar plus a legend that carries
    **icon + label + count**, so color is never the sole channel (the status
    palette is exempt from the categorical rule precisely because it ships with a
    label).
  - **Recency histogram** in the same card (fills the previously half-empty space):
    projects bucketed by last-activity age (`state.age_days`, real clocks across
    session/fs/git, **not window-bounded**) — hoy / 1–3d / 4–7d / 8–30d / >30d,
    with an honest `sin dato` bucket for stateless projects. Single measure → one
    hue + direct labels.
  - **Top by activity** (sessions) and **top by delivery** (merged PRs) — horizontal
    bars, **one hue per measure + direct labels** (not a categorical rainbow).
  - **Tri-state honesty in the delivery chart** — a hatched `sin repo` track plus a
    note keep the outcome gap visible in-chart (real-0 ≠ not-measurable), driven by
    the same `isMeasurable()` predicate the Part-A column uses, so they can never
    disagree.
  - **Palette discipline** — the provider trio fails as a color-only identity
    channel (cyan↔purple ΔE 14.2, below the 15 floor), so nothing here distinguishes
    series by color alone; validated, not eyeballed.
  - KPIs/charts re-render on the window toggle (window labeled); labels honor
    masking (`cleanName` over `project_label`, never `project_key`).

Follow-up: **#36** (data-accuracy audit of the portfolio signals) remains open.

---

## [1.18.0] — 2026-09-20

Part A of the `/portfolio` UX redesign (#35): a layout + hierarchy pass that
reclaims the wasted horizontal space and makes the view scannable. **Presentation
only** — the resolver / derived-state / outcome computation (#27/#28/#29), the SSE
schema (read-on-load), and `hide_project_names` masking are all untouched. No new
dependencies (zero-dep: the production strip is hand-rolled `<div>` cells, no chart
library).

### Changed
- **#35 — `/portfolio` layout redesign (Part A).**
  - **Production strip fills its column.** The per-project strip was an inline SVG
    with `preserveAspectRatio="xMinYMid meet"` that rendered at its ~65px natural
    width, left-anchored, leaving a ~1200px horizontal void before the stats. It is
    now a flex row of equal-flex cells that spans the full column width. Same
    semantics (cell color = the day's dominant provider, opacity = session volume).
  - **Dense, single-line rows** (~2–3× more projects per screen) replace the
    two-line rows where the name wrapped and the status chip sat below it.
  - **Clean names:** the `github.com/` prefix is dropped (the org already reads as
    the client), names render on one line with an ellipsis, and the full (masked)
    label is in the tooltip.
  - **Outcome is a first-class column** with an honest tri-state: colored
    merged-PR / closed / open counts (merged PRs weighted as the real delivery),
    a real `0 entregado` for a repo that has merged nothing, and `— sin repo` for
    the not-measurable case — no longer conflated as a single grey "— entreg."
  - **Column headers** (proyecto · ses · d · entrega · producción) on a shared grid,
    and the **derived state as a leading color-dot column** that anchors the
    vertical scan (in both the production card and the grouped list).

Follow-ups: **#35 Part B** (KPI tiles + charts) and **#36** (data-accuracy audit of
the portfolio signals) remain open — both out of scope for this layout-only pass.

---

## [1.17.2] — 2026-09-19

Honest failure reporting for `mool repo sync`. Follow-up to #32 (the "0 commits"
caller-message UX tracked in v1.17.1). No new features, no new dependencies.

### Fixed
- **#34 — `mool repo sync` reported "0 commits" on a real git failure.** The
  `git_log_*` helpers now return `None` on failure (rc≠0 or exception) instead
  of `""`, so a genuine git error is no longer indistinguishable from "0 new
  commits". `cmd_repo_sync` reports an error and exits non-zero; `cmd_repo_add`
  warns without failing (the add itself succeeded) and points at `mool repo
  sync` to retry.
- **Data-loss prevention in the daemon.** `GitHarvester` no longer advances the
  stored cursor of a ref whose `git log` failed — it excludes that ref from
  `update_refs` and retries it next cycle. Previously those commits were skipped
  silently (§4).

---

## [1.17.1] — 2026-09-19

Robustness patch for Windows users under the default console codepage
(cp1252). No new features, no new dependencies — `pyproject.dependencies`
stays empty and the MCP server is **not** migrated to the `mcp` 2.x API (the
version pin is a stopgap; UX of the "0 commits" caller message is tracked as
follow-up #34).

### Fixed
- **#33 — MCP server broken by an unbounded inline dependency.** The PEP 723
  inline dep `mcp>=1.2.0` had no upper bound, so `uv run hub/mcp_server.py`
  resolved `mcp` 2.x (which renamed `FastMCP` → `MCPServer`), and the real
  `ImportError` was swallowed and misreported as "not installed". Pinned to
  `mcp>=1.2.0,<2`; the `except ImportError` now logs with context and the
  startup message **distinguishes "no instalado" from "versión incompatible"**.
- **#31 — CLI crashed with `UnicodeEncodeError` on Windows.** `mool --help`
  (and any non-ASCII output, e.g. the `→` in help text) crashed on a cp1252
  console. The CLI now reconfigures `stdout`/`stderr` to UTF-8 with
  `errors="replace"` on Windows, early in the entrypoint.
- **#32 — `mool repo sync` crashed (and silently reported "0 commits") on
  non-ASCII commit messages on Windows.** The `git log` subprocess calls fell
  back to the locale encoding (cp1252) and failed to decode accented commit
  messages. All `git_utils` subprocess calls now pin `encoding="utf-8"`,
  `errors="replace"`; a git failure is **logged with context** instead of
  masquerading as an empty history.

---

## [1.17.0] — 2026-09-19

Third and final unit of the **Project Intelligence** epic (#26): the portfolio
grows a third tier — **client/org → project → materials** — so the work reads
by *who it's for*, not just as a flat list of repos. **Closes epic #26**
(Observe → Correlate, from effort to outcome, is now whole).

### Added
- **Unified client/org hierarchy (#29)** — a read-layer projection
  (`hub/cache/portfolio_clients.py`) that hangs a client tier over the Stage-1
  project grouping. A **client attribution ladder** decides, per project, who it
  belongs to (first match wins):
  - **Manual override** (`client_overrides`: `project_key → client`) → **git-remote
    owner** (primary: `github.com/<org>/<repo>` → org) → **parent-folder
    convention** (gitless fallback: `~/work/<client>/<project>`).
  - Orgs are matched **case- and underscore-insensitively** (`_acme` /
    `Acme` → `acme`), so a non-git materials folder **reconciles onto the
    same client node** as the git products under it — two feeds (filesystem +
    GitHub org) of the one tree.
- **Client classification** — a known client org (`[workspace] client_orgs`,
  curatable) becomes a **client node** grouping its projects; the owner's own org
  (`personal_orgs`) shows its projects **loose** (no client node); an unknown git
  org lands in the **externos / referencia** drawer (cloned deps/repos); a shared
  workspace of the owner's own (e.g. `SHARED-WORKSPACE`) stays a **top-level node**,
  never forced under a client.
- **Auto-seed for `client_orgs`** — computed from the two stores (github.db repo
  owners ∪ workspace.db orgs with ≥2 projects), firing **only when the owner
  identity is known** (`personal_orgs` / `[user] github_handle`). Owner-curatable.
- **Client-level rollup (contributor-agnostic)** — effort (session/fs/git touches;
  `active_days` **UNIONed** over real day sets, never summed), **outcome**
  (merged-PR / closed-issue / open-issue, all authors summed, none surfaced), and
  the **hottest** project state (activo ≻ enfriándose ≻ estancado ≻ entregado ≻
  pausado) all roll up to the client node, each carrying its evidence.
- **Config `[workspace]`** — `client_orgs`, `personal_orgs`, `client_overrides`
  (all optional; serialize/parse alongside `hide_project_names`).
- **Dashboard `/portfolio`** — renders the collapsible client tier + externos
  drawer, read-on-load; `hide_project_names` masks client and project labels
  (join keys untouched).

### Notes
- **Starts invisible** — with no owner identity configured the projection is a
  **flat no-op**, byte-for-byte the pre-#29 portfolio. One config line activates
  it: `[workspace] personal_orgs = ["<your-org>"]` (or `[user] github_handle`),
  and the auto-seed does the rest.
- **Invariants held** — `delivery_candidate` (#22), the outcome layer (#27) and
  derived state (#28) are **consumed, not changed**; resolver (#20), watcher
  (#21), the `project` field, `events.db`/`github.db` (read **read-only**) and
  the SSE stream are untouched; `author` is never surfaced (team latent, deferred
  to v2.x Org-Scale). Zero new dependencies.
- **Follow-up [#30](https://github.com/fmicalizzi/moolmesh/issues/30)** —
  container split (e.g. `SHARED-WORKSPACE` decomposed into its distinct
  projects/clients) needs re-anchoring at the resolver layer and is deferred; the
  shared workspace renders as its own node until then.

---

## [1.16.0] — 2026-09-19

Second unit of the **Project Intelligence** epic (#26): the portfolio stops
showing effort and outcome as two separate figures and **fuses them into one
honest per-project state** — the integrator of the epic.

### Added
- **Derived project state — the activity ↔ outcome fusion (#28)** — every
  canonical project now carries a single **state** chip in the `/portfolio` view
  (both the production strip and the grouped project list), derived by fusing
  **local activity** (session ingest / filesystem / git) with the **GitHub
  outcome** layer (#27, merged PRs / closed & open issues):
  - **🟢 activo · 🟡 enfriándose · 🔵 entregado · 🟠 estancado · ⚪ pausado.**
    Recent activity reads *activo*; tapering reads *enfriándose*; a quiet project
    is split by its outcome — a merged-PR/closed-issue that **closed the burst**
    is *entregado* (a git **fact**; for a gitless project the `delivery_candidate`
    heuristic (#22) stands in, never conflated), a repo with **open issues still
    hanging** is *estancado*, and quiet-with-nothing-open is *pausado*.
  - **Honest clocks only.** Quiescence age is measured from the *real* last
    activity — session ingest epoch (`events.created_at`, honest even on resumed
    sessions), `path_touches.last_seen`, and `git_commits.timestamp`, all
    normalized to aware UTC via `_parse_ts` — **never** the backfill `first_seen`
    artifact, never the unreliable session `duration`. A project with no real
    activity gets **no state** (evidence-first, never fabricated).
  - **`outcome_measurable` (has-repo vs not).** Taken from the *repos* side of
    `github.db`, so a repo-backed project with **0 PRs is still measurable** (it
    can be *estancado* when issues hang), while a **gitless** project's outcome is
    *not measurable* — it falls to `delivery_candidate`/activity, never to
    *estancado* for lacking PRs it could never have.
  - **A read of evidence, surfaced with its basis** — each state carries the
    signal that determined it plus its last-activity age, exactly the
    `delivery_candidate` discipline: never a bare flag asserted as truth.
  - **Absorbs the cold-projects view (#25).** The quiet states
    (*pausado/enfriándose/estancado*) are the "cold" surface, each shown with its
    last-activity age — #25 folds into this unit.

### Unchanged (invariants held)
- `delivery_candidate` detection (#22), the workspace resolver (#20), the
  filesystem watcher (#21), the `project` layer, and the SSE hot path are all
  untouched — this unit only **consumes** existing data. `events.db` and
  `github.db` are read **read-only** (`mode=ro`); the shared events.db ingest
  scan is handed from the production view into the state layer so the hot path
  reads it once. `author` is never surfaced (contributor-agnostic, team latent).
  Zero new dependencies; zero-cloud; separate stores held; the state chip carries
  only tokens/ints (no labels) so `hide_project_names` still holds.

## [1.15.0] — 2026-09-19

First step of the **Project Intelligence** epic (#26): the portfolio moves from
measuring *effort* to also surfacing *outcome*.

### Added
- **Outcome layer — authoritative delivery in the production view (#27)** — the
  `/portfolio` production view now shows, next to the effort columns (sessions ·
  active days), the **delivery already recorded in `github.db`**: **merged PRs,
  closed issues, and open issues** per **canonical project** (the Stage-1
  `workspace_classification.project_key`, so agent-harness folders fold into
  their real project). e.g. *shop: 39 ses · 10d · 180 PR · 101 cerr · 52
  abiertos*.
  - **Authoritative fact, not heuristic.** A merged PR / closed issue is a
    **fact** for git-backed projects — a different signal from
    `delivery_candidate` (#22, which stays the heuristic for gitless projects).
    The two are never conflated.
  - **Contributor-agnostic (team latent).** All authors are summed at project
    level (owner + collaborators + agents); no per-person breakdown, and the
    `author` column is never surfaced — the model carries the team dimension
    latently for a future org-scale unit.
  - **All-time totals**, labelled as such in the UI (a tooltip) so they never
    read as window-scoped like the effort columns; they attach only to projects
    already visible in the window (no phantom rows).
  - **`github.db` read-only.** The join goes one direction only — the portfolio
    reads `github.db` (`mode=ro`); nothing writes back. `workspace.db` and
    `events.db` are untouched by the read.
- **Explicit folder-monitoring opt-in — `[workspace] filesystem_monitoring` flag
  (#27)** — folder monitoring (the Phase B filesystem watcher) was already opt-in
  (it runs only when a root is marked); this makes it an **explicit, discoverable
  toggle**. Default `true` (preserves current behavior). The flag gates **only**
  the filesystem watcher — agents, GitHub ingestion, and the whole portfolio
  (including the new outcome layer) stay on regardless. The `/portfolio`
  dashboard shows the folder-monitoring state (on/off) and how to enable it
  (read-on-load; no SSE change).

### Unchanged (invariants held)
- `delivery_candidate` (#22), the workspace resolver, the filesystem watcher
  logic, `events.db`, the `project` layer, and the SSE hot path are all
  untouched — this unit only **consumes** existing data. Zero new dependencies;
  zero-cloud; separate stores held; `hide_project_names` masks every new label.

## [1.14.0] — 2026-09-18

### Added
- **Portfolio Stage 2 — production-over-time view (#24)** — the `/portfolio` view now
  leads with an honest production chart: one **contribution strip per canonical project**,
  a cell per day of the window, shaded by the number of sessions that day.
  - **Effort, not duration.** Each session is a unit of work; duration is never used
    (resumed sessions carry original timestamps spanning months, and formats are
    inconsistent across providers). Per project the strip reports **session count + active
    days**.
  - **Honest ingestion dating.** Every session is dated by `MAX(events.created_at)` — the
    ingestion epoch, honest even for resumed sessions (shipped in #18) — bucketed to the
    **local** day (consistent with the #23 rollup timezone fix). `first_event_at` /
    `last_event_at` (original, misleading on resumed sessions) are not used.
  - **Canonical aggregation.** Sessions roll up over the Stage-1 canonical project
    (`workspace_classification.project_key`), so harness/scratchpad folders fold into their
    real project instead of surfacing as projects of their own.
  - **Multi-provider.** A project unites sessions across claude / codex / opencode / …;
    the strip is **colored by the day's dominant agent** (full per-provider breakdown on
    hover). Ordered by most-recent activity (hot on top).
  - **Window toggle** 4 days / week (7d) / month (30d) — read-on-load, re-fetch per range;
    per-row totals are scoped to the window (a session touching N projects counts in each,
    so totals are not additive across rows).
  - **Deliverables** = image/video artifact count (by extension) from `path_touches` (the
    filesystem watcher). It reads **0 until a root is marked** (`mool workspace root add`)
    and is surfaced honestly (never a silent zero).
  - **Surface** — new `get_portfolio_production(days)` MCP tool + read-layer helper, new
    `/api/workspace/portfolio/production` route. All reads are strictly read-only over
    `events.db` + `workspace.db`; `hide_project_names` masks chart labels exactly as it
    does the tables. Charts are hand-rolled **inline SVG** — zero dependencies.
  - **Additive** — the resolver (#20), watcher (#21), `events.db`, the `project` field,
    `delivery_candidate`, SSE and the Stage-1 classification are untouched (consumed only).
    **No client attribution (Stage 3)** — that stays in epic #24. A follow-up for a
    "cold projects" view (projects with no activity in the window) is tracked as **#25**.

### Fixed
- **Portfolio caret on leaf projects** — the expand caret (and its click/hover affordance
  and empty "Sin subdirectorios anidados" placeholder) no longer appear on projects with
  no nested children. Leaf rows keep an empty caret gutter so names stay column-aligned;
  only projects with children are expandable.

---

## [1.13.0] — 2026-09-18

### Added
- **Portfolio Stage 1 — collapse harness noise + hierarchical grouping (#24)** — the
  `/portfolio` view identified real *projects* instead of listing 376 flat folders. On a
  real machine ~49% of workspaces are agent-harness folders (scratchpad
  `/private/tmp/claude-*`, session storage `~/.claude/projects/`) whose names encode a
  real project. A new **read-layer classifier** (`hub/cache/portfolio_classifier.py`)
  maps every workspace into the epic's 4-category taxonomy and materializes it into an
  additive, **fully-rebuildable** `workspace_classification` table (contrast the durable
  `workspace_rollup`):

  - **A. Harness → collapse** onto the real project. Primary: the scratchpad embeds the
    session uuid, so the real `cwd` is read from `events.db` (read-only) — no decode.
    Fallbacks: exact match of the encoded segment against known real dirs
    (`encode_match`), then a filesystem-validated decode. The naive `replace('-','/')`
    decode is **lossy** (Claude encodes `/`, `_` and `-` all to `-`), so `widget-services`
    is never split into `widget/services`.
  - **B. Deep subdirs** and **C. materials/reports/exports** nest under their nearest real
    ancestor (the project anchor).
  - **D. Config dotfolders** de-prioritized (D1 nested config) or orphaned (D2 home-level
    dotfolders + degenerate/system roots → a collapsed "sin clasificar / herramientas"
    section).

  On the owner's real DB: **376 flat workspaces → 72 project groups; 181 harness folders
  collapsed** (125 via session `cwd`, 55 via encode-match, 1 unresolved), 27 unclassified.

  - **Surface:** new `get_portfolio_grouped` MCP tool + store method (harness activity is
    folded **at read time** — the rollup is never re-keyed), a `collapsed_harness` count
    per project (nothing is deleted — it is grouped), `hide_project_names` masking recurses
    into project labels and nested children.
  - **Dashboard:** `portfolio.html` renders projects with expandable nested children and a
    collapsible "sin clasificar" section (read-on-load; SSE untouched).
  - **CLI:** `mool workspace classify`, and `mool workspace portfolio --grouped`;
    classification is refreshed by `rollup`/`backfill`.

  Invariants honored: zero-dep, `events.db` read-only (verified zero writes), `workspace.db`
  additive; resolver (#20), watcher (#21), `project`, `delivery_candidate` and SSE untouched.
  No charts (Stage 2) or client attribution (Stage 3).

---

## [1.12.1] — 2026-09-18

### Fixed
- **Rollup day-bucketing now UTC for git (#23)** — the portfolio rollup folds three
  signals per `(workspace, day)`, but git commit times are stored **naive-local**
  (`git_store` migration 3) while session/filesystem days are UTC, so `build_rollup`'s
  raw `substr(timestamp,1,10)` dated each commit by its **local** calendar day — a commit
  near local midnight landed ±1 day off the filesystem/session activity in the same
  workspace. `_read_git_commits` now buckets each commit on its **`_parse_ts`-normalized
  aware-UTC** timestamp (`dt.date().isoformat()`), so all three signals share one clock.
  Session/filesystem bucketing, `git_store`, and `delivery_candidate` are untouched
  (quiescence already normalized via `_parse_ts`).
- **Note:** git `last_activity` is now emitted in **UTC-aware** form
  (`…T16:00:00+00:00`) instead of the old naive `…T10:00:00`, unifying all three signals
  on one clock. A dashboard column that renders it shifts visibly by the UTC offset —
  this is expected. Existing `workspace.db` rollups carry stale git rows from the
  local→UTC day remap and need a one-time surgical reconcile (zero `git_touches`, prune
  empty rows, re-run `mool workspace rollup`); see the `workspace_rollup` schema note.

---

## [1.12.0] — 2026-09-17

### Added
- **Workspace axis — Phase C: portfolio rollup + `delivery_candidate` (#22)** — the
  final phase of the Workspace axis (VISION §6). Turns the attributed path-touches into
  a **machine-wide portfolio** and adds a **local delivery signal** — completing the
  axis (A + B + C); only the deferred cross-machine Phase D (v2.x) remains.

  - **Signal-agnostic portfolio rollup** — a materialized projection over the workspace
    tree (`workspace_rollup` in the separate `workspace.db`, keyed by `(workspace, day)`,
    additive via `CREATE TABLE IF NOT EXISTS`). A node lights up whether the activity
    came from a **session** (`path_attributions`), the **filesystem** (`path_touches`),
    or **git** (`github.db` commits) — a genuine UNION over three differently-shaped
    sources, folded in at build time so the read surface stays a single-table query.
    Git is resolved via the same identity ladder as Phase A, so a repo root and a deep
    session/fs path collide on **one node**. Keyed `INSERT OR REPLACE`, never
    wipe-and-rebuild (the rollup is the only durable per-day filesystem record).
    Per-signal counts are reported separately (never summed — incommensurable units);
    each node reports which `sources` lit it.
  - **`delivery_candidate` (correlate)** — a **local, structural** guess that a
    workspace's work was likely delivered, surfaced as a **candidate with confidence,
    never as a bare "done" flag**. Quiescence is a **precondition only** (indistinguishable
    from a break), measured against the **real clocks** (`path_touches.last_seen`, git
    commit times, session `ended_at`/`last_event_at` from #16 — read-only, never the
    backfill-pinned `path_attributions.first_seen`). A row is written only when a
    **second co-occurring signal closed the burst**, and the firing signal is **recorded
    per row** (auditable): `session_close` (real `ended_at`), `git_commit`, or
    `root_artifact` (a new file at a git workspace's root with an extension outside the
    working set). **No LLM** — a structural signal, not an inference. Three timestamp
    formats (git stores naive-local, sessions use `Z`, filesystem uses UTC offset) are
    normalized to aware UTC before any comparison.
  - **Dashboard — first frontend surface of the axis** — a **read-on-load** portfolio
    view (`/portfolio` + `/api/workspace/portfolio` and `/api/workspace/delivery`) that
    queries `workspace.db` on load. **The SSE schema is untouched** (no API-version bump)
    and the events hot path is not affected.
  - **CLI** — `mool workspace rollup` (rebuild rollup + run the detector),
    `mool workspace portfolio`, `mool workspace delivery`.
  - **MCP** — new read-only tools `get_portfolio`, `get_workspace_activity`,
    `get_delivery_candidates`. All new read surfaces pass through
    `_mask_workspace_rows` (and `root_artifact` paths are additionally masked), so
    `hide_project_names` keeps working on the new views.
  - **Untouched by construction:** the `project` field, the MCP session contract,
    `linker.py`, and `events.db` (opened read-only) — no changes. Zero new dependencies.

### Known limitations
- **Rollup day-bucketing timezone edge (#23)** — the per-day rollup buckets each source
  on its raw ISO date string, so git days remain in local time while session/filesystem
  days are in UTC. This produces a ±1-day edge effect for commits near local midnight.
  Quiescence detection is unaffected (it normalizes all timestamps to UTC first).
  **Resolved in [1.12.1]** — git is now bucketed on UTC via `_parse_ts`.

---

## [1.11.0] — 2026-09-17

### Added
- **Workspace axis — Phase B: filesystem watcher (#21)** — makes a project visible even
  when **no agent and no git** ever touched it: a materials-gathering folder, a non-CLI
  tool whose output is only observable by path (e.g. Pencil `.pen` files), or
  non-software work. This is the *portfolio half* of the Workspace axis (VISION §6) — it
  observes the **work**, not just the sessions — completing what Phase A began.

  - **Filesystem watcher** (`hub/watchers/workspace_watcher.py`) — a pure-stdlib,
    standalone watcher (it never imports `EventStore` or the SSE hot path) that mirrors
    the session-watcher `discover → cursor → emit → sleep` loop. **Bounded recursive
    scan + per-root mtime cursor** — no watch-per-file, so there is **no
    file-descriptor ceiling**. The cursor is anchored to `scan_start − 1s` (not
    `max(mtime)`), so a file written mid-scan is re-seen next cycle instead of being
    dropped. First cycle reads everything under the root — that *is* the backfill.
  - **Opt-in marked roots (privacy by design)** — with no roots configured the watcher
    observes **nothing**. Root `/` is valid (autonomous-agent server) but never a
    default. **Containment = correctness:** built-in default excludes (VCS internals,
    dependency dirs, build outputs, OS/cloud sync + cache folders) are pruned in-place
    during the walk, plus per-root extra excludes and a `max_depth` bound. Symlinked
    directories are not followed (loop-safe).
  - **`path_touches` + `fs_cursors` in the separate `workspace.db`** — additive tables
    (created via `CREATE TABLE IF NOT EXISTS`, so they land on existing v1.10.0
    databases with no migration). Each touch is resolved to its owning workspace via the
    Phase A resolver (#20) and upserted on `path` (self-healing: if a directory later
    gains a `.git`, the same path re-attributes to the git workspace). **Zero new writes
    to `events.db`** — the events hot path / SSE stay untouched by construction.
  - **CLI** — `mool workspace root {add,list,remove}` (manage marked roots) and
    `mool workspace touches <workspace_key>` (filesystem touches per workspace).
  - **MCP** — new read-only tool `get_workspace_touches`; `list_workspaces` and
    `get_session_workspaces` gain a filesystem-`touches` count. All honor the new
    `hide_project_names` privacy flag (masks the visible label while keeping the
    `workspace_key` join handle stable).

  **No change to what shipped:** the existing `project` field, the existing MCP contract,
  `events.project`, `linker.py`, and the Phase A resolver (#20) are all **unchanged** —
  Phase B *consumes* the resolver, it does not modify it.

## [1.10.0] — 2026-09-17

### Added
- **Workspace axis — Phase A: `path → workspace` resolver (#20)** — recovers correct
  multi-project (M:N) attribution of agent work by mapping each absolute
  `events.file_path` to the project that *owns the file*, rather than to the session's
  directory name. A session in `~/work` editing `~/work/repo-a/x.py` and
  `~/work/repo-b/y.py` now lights up **two** workspaces — impossible before, when one
  event carried exactly one `project`. This is the *recovery half* of the Workspace
  axis (VISION §6): correct attribution of *agent* work over data MoolMesh already
  persists — **not** the full portfolio, which awaits the Phase B filesystem watcher.

  - **Identity ladder `git-remote → git-root → path-hash`** (`workspace_resolver.py`) —
    resolves each path to its closest project marker with a stable identity that
    survives rename, move, or clone, and that still exists when there is no git at all.
    `.git/config` is parsed by hand (Python's `configparser` mis-reads git's
    tab-indented keys); **no `git` subprocess is ever spawned**.
  - **Separate `workspace.db`** (`workspace_store.py`, `~/.moolmesh/workspace.db`) — a
    distinct store per invariant §2.4, with additive run-once migrations and
    self-healing upserts. `backfill_from_events` opens `events.db` **read-only**
    (`mode=ro`) and **never writes to it**; the hot path / SSE stay untouched.
    **Absolute paths only:** the backfill attributes absolute `file_path` rows and
    **skips non-absolute ones** (for those, `events.file_path` holds Bash command
    strings, not paths), reporting the skipped count rather than guessing.
  - **CLI** — `mool workspace {backfill,list,session,sessions}`.
  - **MCP (3 new read-only tools)** — `get_session_workspaces`,
    `get_workspace_sessions`, `list_workspaces`. Each is guarded to return `[]` when
    `workspace.db` is absent, so the tools are safe to call before any backfill.

  **No change to what shipped:** the existing `project` field (derived from the session
  directory and consumed by agents over MCP), the existing MCP contract,
  `events.project`, and `linker.py` are all **unchanged**. The resolver is purely
  additive and reads `events.db` read-only.

## [1.9.0] — 2026-09-17

### Added
- **Ingest-based `last_activity_at` on session export** — `get_session_detail` now
  returns `last_activity_at`, the ISO-8601 UTC time of the most recent ingest for
  the session (`MAX(events.created_at)`). Unlike `last_event_at` — which carries the
  original message timestamp and can be days old in a *resumed* session
  (`claude --resume`) — this field is monotonic and reliably populated, so age-based
  tooling (e.g. stall monitors) no longer misclassifies a freshly-resumed session as
  abandoned. `last_event_at` is unchanged; the new field sits beside it.
- **Per-event ingest epoch on session export** — `get_session_events` now includes
  `created_at` (the raw ingest epoch, `events.created_at`) on each event, letting
  consumers reason about ingest recency independent of the original message timestamp.

  Note the deliberate type asymmetry: the session-level `last_activity_at` is a
  formatted ISO-8601 string (consistent with the other session timestamps), while the
  per-event `created_at` is the raw epoch float. For large sessions, the export's event
  list is capped (default 500), so `last_activity_at` may be more recent than the max
  `created_at` among the exported events — this is correct: it reflects the whole
  session's latest ingest.

### Changed
- **`session.is_active` now means "no end observed", not "alive" (#16)** — the field flips to `false` only on a terminal signal *observed in the session file*, never inferred from event recency (per #16 ↔ #22). Today the sole terminal signal is a Claude `/exit` local-command. Consumers building a stall-monitor should read `is_active: false` as "session end was observed"; a `true` value means only that no end has been seen yet. The four other providers (Codex, Qwen, OpenCode, Cursor) are unchanged and continue to report `is_active: true`. Two additive columns record *why/when* a session ended — `ended_at` and `ended_reason` (e.g. `"exit_command"`) — both exposed via `mool export --format json` and MCP `get_session_detail`.

### Fixed
- **`session.first_event_at` frozen empty (#16)** — when a session's first observed entry carried an empty timestamp (common on Claude summary/meta lines), `first_event_at` stayed `""` forever because `ON CONFLICT` only refreshed `last_event_at`. Empty timestamps are no longer persisted, and `first_event_at` now backfills to (and keeps) the earliest valid timestamp once one arrives.
- **Tool results no longer classified as user messages (Claude)** — on disk, tool
  outputs ride inside `role="user"` entries as `tool_result` content blocks. The
  Claude adapter's `_map_role` only detected `tool_result` under the `assistant`
  branch, so these entries were ingested as `event_type="user"`, conflating "a human
  typed something" with "a tool returned output". The `user` branch now mirrors the
  assistant predicate: a `user` entry whose content is a `tool_result` block with no
  text maps to `tool_result`; a `user` entry with real text still maps to `user`.
  This makes the user-message analyzer, the CLI digest, and MCP `search_events`
  with `event_type="user"` return a smaller, honest set. Tool-result events carry
  `tool_name=None`, so they remain excluded from tool stats (`tool_name IS NOT NULL`).
  **Not retroactive:** the fix applies to new ingestion only; already-stored events
  are not reclassified (no backfill). Claude-only; other providers unchanged.

---

## [1.8.5] — 2026-09-14

### Fixed
- **Codex watcher crash on None fields** — `event_msg_text`, `text`, and `reasoning_text` could be `None` in certain Codex events, causing `AttributeError` on `.strip()` that killed the watcher thread permanently.
- **Codex `function_call_output` with list payload** — Codex can emit `output` as a list of content blocks instead of a string. The parser now normalizes it to string, fixing `sqlite3.ProgrammingError: type 'list' is not supported`.
- **Ghost `[user input]` events from Codex** — internal protocol signals (`item_completed`, `thread_settings_applied`) and empty user messages were being stored as `[user input]` with no useful content. Now filtered out.
- **Watcher thread resilience** — `_harvest_file` only caught `OSError`; any other exception (e.g., `AttributeError`, `ProgrammingError`) killed the watcher thread for the rest of the session. Now catches all exceptions, logs them, and continues.

---

## [1.8.4] — 2026-07-24

### Added
- **MCP pagination: `offset` parameter** — `get_session_events`, `get_recent_events`, and `search_events` now accept `offset` for cursor-based pagination. Previously, agents hitting sessions with 100+ events had no way to reach events beyond the first page.
- **MCP event ordering: `order` parameter** — `get_session_events` now accepts `order="desc"` to return newest events first. Agents reviewing long sessions can get the latest activity in a single call instead of paginating from the start.

---

## [1.8.3] — 2026-07-13

### Fixed
- **CI sync-assets failing on release** — `pip install -e .` didn't install dev dependencies, so `pytest` was missing in the runner. Changed to `pip install -e ".[dev]"`.

---

## [1.8.2] — 2026-07-13

### Fixed
- **`IncompleteRead` crash loop on large repos** — `GitHubClient._request()` now catches `http.client.HTTPException` (covers `IncompleteRead`, `RemoteDisconnected`, `BadStatusLine`). Previously only caught `URLError`/`OSError`/`TimeoutError`, causing unhandled exceptions every 15 seconds for repos with large API responses.
- **Same except gap in `OpenAICompatClient`** — `chat()` and `is_available()` now also catch `HTTPException`.
- **`json.loads` on truncated body** — `rest_get()` and `graphql()` now handle `JSONDecodeError` from partial/corrupt response bodies.
- **`resp.read()` failure after successful `urlopen()`** — separated into its own try/except so a truncated body returns `(0, {}, b"")` instead of an unhandled exception.
- **Log spam on persistent GitHub API errors** — `GitHubHarvester` now uses per-repo error counters with backoff: full traceback on first failure, one-line summary on consecutive identical errors, reset on success.

### Added
- **Retry with backoff in `_request()`** — up to 2 retries with 1s/2s backoff for transient network errors. HTTP 4xx/5xx are not retried.
- **Pagination in `list_issues()`** — follows GitHub's `Link` header for up to 10 pages (1000 issues). ETag conditional applies only to page 1 (sort=updated desc: if page 1 unchanged, nothing changed).

---

## [1.8.1] — 2026-07-06

### Fixed
- **Daemon crash on Windows due to cp1252 encoding** (#14) — ASCII art banner uses Unicode block characters that `cp1252` can't encode. Daemon subprocess now runs with `PYTHONIOENCODING=utf-8`.
- **Stale PID file blocking all daemon commands on Windows** (#15) — `read_pid()` now catches `OSError` (raised by `os.kill(pid, 0)` on Windows for certain stale PIDs).

---

## [1.8.0] — 2026-07-06

### Added
- **Windows daemon support** — `mool daemon start` now works on Windows via `subprocess.Popen` with `CREATE_NO_WINDOW`. Same commands on all platforms: `start`, `stop`, `status`, `restart`.
- **`uv` as recommended Windows installer** — `uv tool install moolmesh` handles PATH and MCP deps automatically.

### Changed
- Quick Start updated to recommend `mool daemon start` over `mool dashboard`.
- Windows section in README now lists `uv` as primary install option.

---

## [1.7.4] — 2026-07-06

### Fixed
- **`mool mcp setup` failing on `uv` environments** — when `uv` is available, skip the `mcp` package check entirely since `uv run` resolves PEP 723 inline deps automatically. Previously demanded `pip install mcp` which doesn't exist in uv-managed venvs.

---

## [1.7.3] — 2026-07-06

### Fixed
- **`mool --version` showing stale version** — now reads from `importlib.metadata` instead of a hardcoded string in `hub/__init__.py`.

---

## [1.7.2] — 2026-07-05

### Fixed
- **Codex parser field mismatch** — reading `payload.content` instead of `payload.message`, causing blank user messages in reports.
- **Codex event subtype classification** — all 11 `event_msg` subtypes now classified correctly (were all treated as USER).
- **Cursor sessions silently discarded** — added Cursor parser/adapter to batch reporter.
- **Windows path handling** — centralized with `_normalize_path_str()` and `_split_path()`, fixing 8 locations that assumed Unix `/` separators. Strips `\\?\` Extended-Length Path prefix.
- **Daemon graceful degradation on Windows** — uses `taskkill` instead of `signal.SIGKILL`, catches `ConnectionAbortedError` in SSE handler.
- **PID file encoding** — added `encoding="utf-8"` to read/write.
- **WAL pragma defensiveness** — try/except on `PRAGMA journal_mode=WAL` for exotic filesystems.

### Changed
- README: `pipx install` as primary method, PEP 668 note, Windows section with PATH troubleshooting, dual-OS venv instructions.
- Added Python 3.14 classifier to `pyproject.toml`.

### Removed
- Dead code: `KqueueWatcher`, `PollingWatcher`, and orphaned test.

---

## [1.7.1] — 2026-06-29

### Added
- **`mool mcp setup` — universal MCP client configuration** for all major AI agents: Cursor (`mool mcp setup cursor`), Codex (`mool mcp setup codex`), Qwen (`mool mcp setup qwen`), OpenCode (`mool mcp setup opencode`). Each uses its native config format.

---

## [1.7.0] — 2026-06-29

### Added
- **Cursor provider** — MoolMesh now auto-discovers and ingests Cursor agent/composer conversations. Bubbles are read incrementally from Cursor's global `state.vscdb` (`cursorDiskKV`) by `rowid`, and attributed to projects via each workspace's `composer.composerData` + `workspace.json` mapping. Captures user/assistant messages, per-bubble `tokenCount`, tool/file hints, and composer line/file statistics in session metadata.
- New per-provider quartet: `hub/models/cursor.py`, `hub/parsers/cursor_parser.py`, `hub/adapters/cursor_adapter.py`, `hub/watchers/cursor_watcher.py`; `Provider.CURSOR`; `discover_cursor()`; dashboard provider styling.
- Multi-platform Cursor base path (macOS / Linux / Windows), read-only DB access (`?mode=ro`, WAL-safe), and graceful degradation on unrecognized schema.
- 18 new tests across models, parser, adapter, watcher, discovery, and server registration.

### Notes
- Cursor stores no per-message timestamps locally; MoolMesh approximates them from composer metadata. Token counts come from Cursor's own `tokenCount` and may not split input/output.

---

## [1.6.3] — 2026-06-29

### Fixed
- **`mool mcp setup` idempotency** — handles existing registrations by removing before re-adding instead of failing. Detection reads `~/.claude.json` directly (user scope only).

---

## [1.6.2] — 2026-06-29

### Added
- **`mool mcp setup`** — cross-platform MCP server configuration command. Auto-detects install method (pipx/pip/source) and OS. Supports `claude-code`, `claude-desktop`, and `json` targets. `--install-deps` auto-installs `mcp` package, `--dry-run` previews changes.

---

## [1.6.1] — 2026-06-26

### Fixed
- Dynamic version display in dashboard and landing page.
- Token-conscious limits on MCP server tools (`get_sessions`, `get_active_sessions`, `get_session_events`).
- `text_mode` parameter for `get_session_events`: `none` | `snippet` | `full` (replaces `include_full_text` boolean).

### Changed
- SVG banner replaces static PNG.

---

## [1.6.0] — 2026-06-26

### Added
- **Cross-session linking** — `session_links` table tracks relationships between sessions across providers with type (`continues`, `references`, `reviews`, `temporal`) and confidence score. (#6)
- **`mool link`** — explicitly link two sessions by ID with `--type` flag.
- **`mool chain`** — view the chain of linked sessions (predecessors and successors). `--json` for agents.
- **`mool detect-links`** — Phase 2 temporal detection: finds sessions in the same project that share files within a configurable time window. `--auto` stores detected links automatically.
- **`mool query chain`** — agent-friendly JSON output of session chains.
- **`get_session_chain` MCP tool** — read-only query of linked sessions for agents connected via MCP.
- **`get_session_detail` enriched** — automatically includes `linked_sessions` when links exist, so agents see related sessions without a second call.
- 26 new tests for link creation, dedup, chain queries, temporal detection, and MCP integration.

### Changed
- MCP server stays fully read-only (`?mode=ro`) — links are created via CLI, read via both CLI and MCP.

---

## [1.5.0] — 2026-06-26

### Added
- **Full text storage** — new `event_content` table stores complete message text alongside the truncated 120-char summary. The events table stays lean for SSE/dashboard; full text is queried on demand.
- **Session export** (`mool export`) — generates complete transcripts of any AI session. Supports `--format markdown` (default) and `--format json`, with optional `-o` file output.
- **Full-text search** — `mool query search "text" --full` searches across complete session content instead of truncated summaries. Also available as MCP tool `search_session_content`.
- **`get_session_events` MCP tool** — retrieves all events from a session with optional `include_full_text` parameter.
- **Session metadata table** — `sessions` table captures titles, models, git branches, costs, and initial prompts. Automatic backfill from existing events on first startup. (#4)
- **`mool sessions` CLI** — lists sessions with human-readable output. Filters: `--hours`, `--provider`, `--branch`, `--json`. (#7)
- **Git branch correlation** — `--branch` filter on `mool sessions` + `get_branch_sessions` MCP tool. Claude's `gitBranch` field now stored in sessions table. (#9)
- **`to_session_meta()` on all 4 adapters** — Claude, Codex, OpenCode, Qwen adapters extract provider-specific metadata (titles, costs, git branches, CLI versions) into the sessions table.
- 22 new tests for full text storage, export, and search. 17 new tests for session metadata.

### Fixed
- **Parser truncation removed** — tool output previously cut at 500 chars in opencode_parser, qwen_parser, and codex_adapter is now stored in full.
- **OpenCode parser ignoring session title** — `_row_to_entry()` now uses the `session_title` column that was already SELECTed but never mapped.

### Changed
- `UnifiedEvent` gains `full_text: str | None` field. `full_text` is stripped from SSE broadcast to keep the dashboard stream lightweight.
- `store_with_offset()`, `store()`, and `store_batch()` insert into `event_content` when `full_text` is present, within the same transaction.

---

## [1.4.3] — 2026-06-24

### Fixed
- **systemd compatibility** — `mool daemon start` auto-detects process supervisors (`$INVOCATION_ID`, `$NOTIFY_SOCKET`) and stays in foreground instead of double-forking. `Type=simple` systemd services now work correctly. (#1)
- **Global install docs** — added "Production Install" section with `pipx install moolmesh` as recommended method and systemd unit file example. (#2)

---

## [1.4.2] — 2026-06-23

### Added
- **`mool query`** — 6 JSON-output subcommands (`events`, `sessions`, `tokens`, `tools`, `search`, `project`) for agents without MCP.
- **`--json` flag** on `status` and `discover` for machine-parseable output.
- **Enhanced `mool status`** — shows live port, events count, and monitored repos from running daemon.

### Fixed
- **Auto port fallback** — if the default port is busy, auto-increments up to 10 tries.
- **Running instance detection** — checks `/health` before trying another port; informs user if MoolMesh is already running.

---

## [1.4.0] — 2026-06-22

### Added (DX & Operations)
- **Daemon mode** (`mool daemon start|stop|status|restart`) — run the dashboard as a background service. Double-fork Unix daemon with PID file (`~/.moolmesh/moolmesh.pid`), log redirection (`~/.moolmesh/daemon.log`), and SIGTERM graceful shutdown.
- **Global CLI install** (`mool install`) — places a shell wrapper in `~/.local/bin/mool` pointing to the venv Python. Works without activating the virtualenv.
- **System diagnostics** (`mool doctor`) — checks Python version, database health, registered repos, GitHub token, port availability, disk space, and daemon status.
- **`mool status`** — quick alias for `mool daemon status` showing PID, uptime, and log size.
- **`mool --version`** — prints `moolmesh X.Y.Z`.
- **`mool repo add` defaults to current directory** — `path` argument is now optional across `add`, `remove`, and `sync`.
- **`GET /health` endpoint** — returns JSON with status, version, uptime, and event count.
- **ANSI colors in CLI** (`hub/colors.py`) — TTY-aware colored output with `NO_COLOR` support.
- **Agent-friendly CLI** (`mool query`) — 6 JSON-output subcommands (`events`, `sessions`, `tokens`, `tools`, `search`, `project`) for agents without MCP. Reuses the same pure functions as the MCP server. Also `--json` flag on `status` and `discover`.
- **PyPI publishing** — trusted publisher via GitHub Actions OIDC. `pip install moolmesh` works.

### Added
- **MCP stdio server** (`hub/mcp_server.py`) — read-only FastMCP server exposing AI session data via stdio transport. 2 resources (`hub://schema`, `hub://projects`) + 6 tools (`get_recent_events`, `get_active_sessions`, `get_token_usage`, `get_tool_stats`, `search_events`, `get_project_activity`). PEP 723 inline deps — runs with `uv run`, no project dependency on `mcp`.
- **Pure function architecture** — all query logic in testable `_get_xxx(db_path, ...)` functions, MCP decorators are thin delegators. Import guard allows pytest to test without mcp SDK installed.
- **Read-only SQLite** — connections use `?mode=ro` URI. Impossible for the MCP server to modify data.
- **29 tests** in `test_mcp_server.py`: fixture DB with 50 events across 3 providers, read-only enforcement, all 6 tools + 2 resources tested with real data, stdio JSON-RPC end-to-end, integration tests against real `~/.moolmesh/events.db`.

### Added
- **OpenCode live watcher** (`hub/watchers/opencode_watcher.py`) — SQLite polling watcher using `rowid` as incremental cursor. Polls `~/.local/share/opencode/opencode.db` every 2s. Extends `BaseHarvester` — same atomic `store_with_offset` pattern as JSONL watchers. ~17 KB/cycle in normal use, batches of 500 rows max (~3.3 MB) during backfill.
- **`parse_incremental()` in OpenCodeParser** — `WHERE pt.rowid > ? ORDER BY pt.rowid ASC LIMIT 500` query with WAL-safe reads. Returns `(entries, new_rowid)` for cursor-based polling.
- **OpenCode in dashboard UI** — full integration across all dashboard components: Provider Tokens chart, Activity (last 60s) timeline, Live Feed filter button, status dot, project cards. Color: magenta (`#d2a8ff`).
- **`get_project_summary()` in EventStore** — SQL-aggregated project list (`GROUP BY provider, project`) queried directly from SQLite. Replaces the in-memory `SessionTracker.get_projects()` for `/api/sessions`, which only saw the last 500 events and missed older Claude projects after OpenCode backfill.
- 7 tests nuevos en `test_opencode_watcher.py`: discover, provider name, parse from zero, incremental no-new-data, incremental picks up new, SSE buffer integration.

### Added
- **Multi-provider LLM** — soporte para OpenRouter, OpenAI, Together, Groq como providers L3. Cualquier API OpenAI-compatible (`/v1/chat/completions`) funciona.
- **Sección `[llm]` en `config.toml`** — reemplaza `[ollama]` como sección canónica. Campos: `provider`, `api_url`, `model`, `api_key`. Backward compatible: configs existentes con `[ollama]` siguen funcionando sin cambios (migración lazy).
- **`OpenAICompatClient`** (`hub/integrations/openai_compat_client.py`) — client genérico para APIs OpenAI-compatible. Mismo contrato que `OllamaCloudClient` (`.chat()`, `.is_available()`). Parsea formato `choices[0].message.content`.
- **`create_llm_client()` factory** (`hub/integrations/__init__.py`) — instancia el client correcto según provider. `"ollama"` → `OllamaCloudClient`, cualquier otro → `OpenAICompatClient`. Retorna `None` si no hay API key.
- **`_resolve_llm_key()` en `DashboardServer`** — cascada de resolución de API key: config → `LLM_API_KEY` env → env específico del provider (`OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `TOGETHER_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY`).
- 18 tests nuevos: 10 en `test_openai_compat_client.py`, 4 en `test_llm_factory.py`, 4 en `test_config.py` (backward compat `[ollama]` → `[llm]`).

### Added
- **`--complete` CLI flag** — full-content mode: no truncation, all messages, all operations, all assistant response parts. Threaded through CLI → `batch_reporter` → analyzers.
- **QA analyzer multi-answer fix** — `current_answer: UnifiedMessage | None` changed to `current_answers: list[UnifiedMessage]`. Was losing all but the last assistant response per turn. New `answer_all` field captures 100% of assistant content (was 9.7%).
- **Analyzer truncation removed in complete mode** — `user_messages` (was 2000 chars → full), `file_ops` (was 30 hot files → all), `efficiency` (was top 20 sessions → all), `qa` (was 30 tools/15 files → all).
- **Memory optimization for `_all` report** — runs sequentially after per-project reports (was parallel), `_opencode_cache.clear()` after each phase, workers reduced from 6 to 4. Prevents doubling peak memory.
- **Report Examples section in README** — CLI examples for auto, project-specific, provider-specific, and complete exports. Compact vs Complete comparison table.

### Added
- **`mool repo sync`** — re-ingests commit history for an already-registered repo without modifying config. Accepts `--days N` or `--all` flags. Dedup via `UNIQUE(repo_id, sha)` — safe to re-run.
- **`get_commit_days()` in GitStore** — `SELECT DISTINCT DATE(timestamp)` for mini-calendar chips based on real git activity, not only cached digest dates. Returns up to 30 days.
- **Loading spinners on navigation** — all sections (commits, authors, hot-files, digest) reset to spinner state before fetching when navigating dates. Eliminates stale data visible for 1–3 seconds.
- **`ollama_status` field in digest response** — DigestEngine now returns `ollama_status` in every digest dict: `not_configured`, `skipped_historical`, `attempted`, `failed`, or `success`. Frontend displays this as a tooltip on the level badge.
- **`delete_cached()` in GitStore** — deletes all digest rows for `(repo_id, date, period)` across all levels. Called by DigestEngine when `force_refresh=True` before saving the new result.
- **Regenerar spinner** — pressing "Regenerar" or "Regenerar Semanal" immediately shows a spinner in the digest text area, replacing stale content during the Ollama call (30–120s).
- **Weekly level badge and technical summary** — `weeklyLevelBadge` and `weeklyTechnical` elements added to the weekly section. Frontend now renders level badge and technical summary for weekly digests, matching daily section parity.

### Fixed
- **Active Projects showing stale data** — `/api/sessions` used `SessionTracker.get_projects()` which only tracked the last 500 events loaded at startup. After OpenCode backfill (356 events), only 144 Claude events fit, hiding most Claude projects. Fixed: endpoint now uses `EventStore.get_project_summary()` which queries SQLite directly with `GROUP BY provider, project` — shows all 106 projects with accurate stats.
- **Dashboard missing OpenCode across all UI components** — Provider Tokens, Activity timeline, Live Feed filter, status dots, and project cards only knew about Claude/Codex/Qwen. Added OpenCode with magenta color (`#d2a8ff`) to all CSS classes, HTML elements, and JS rendering functions.
- **Sprint A: `mool repo sync` missing** — Sprint A items (`versioned migrations`, `git log --all`, `repo add --days/--all`, `_truncate`, `USER_AGENT`, branch extraction fix, `list_cached_digests` aggregate, startup false migration report, `github_handle` double source of truth) are present in `[Unreleased]` from a prior update. No change needed here.
- **Regenerar not updating text** — handler called `renderDigest()` (stats-only) after force fetch, leaving the spinner in place. Fixed: handler now calls `loadDailyDigest()` / `loadWeeklyDigest()` after the force fetch, which fetches from cache and renders text, badge, technical summary, and stats completely.
- **Old L3 cache blocking force-refresh** — `_load_cached()` prioritizes L3 > L2. When force-refresh failed Ollama and saved a new L2, the old L3 row persisted and `_load_cached()` returned it. Fixed: `get_daily_digest()` and `get_weekly_digest()` call `delete_cached()` before saving when `force_refresh=True`.
- **Ollama timeout 30s** — `OllamaCloudClient` used `timeout=30`. Weekly digests (1200 tokens) routinely exceeded 30s, causing silent `TimeoutError` → L2 fallback. Increased to `timeout=120`.
- **"Se pierden los títulos" — h2 visually indistinguishable** — `.digest-text h2` had `font-size: 14px` (1px above body 13px) and inherited `white-space: pre-wrap` from parent, causing whitespace artifacts. Fixed: `font-size: 16px`, `font-weight: 700`, `white-space: normal`, `margin-top: 16px`, `:first-child { margin-top: 0 }`. Added `.digest-text h3` rule.
- **Collapsed digest too small** — `max-height: 120px` with 40px gradient showed only ~3 lines. Increased to `max-height: 320px` (~12 lines visible before fade).
- **Daily title not resetting to "Digest del Día"** — `renderDigest()` skipped title update when `selectedDate` was null (today view). Fixed: title now updates unconditionally with `selectedDate ? formatDisplayDate(selectedDate) : 'Digest del Día'`.
- **Daily collapse state desync** — `loadAllData()` removed `collapsed` class but never re-added it after content loaded. Fixed: `digestExpanded` reset to false at start of `loadAllData()`; `renderDigest()` restores class and button text from `digestExpanded` state.
- **Weekly stats not reset on navigation** — `loadAllData()` reset daily stats (`dailyCommits`, etc.) but not weekly equivalents. Fixed: `weeklyCommits`, `weeklyAdded`, `weeklyRemoved`, `weeklyPRs`, `weeklyIssues` now reset to `…` on each navigation.
- **"Digest del Hoy" heading bug** — when `selectedDate` is null, the L3 heading prefix used `'Hoy'` literal. Fixed to use `formatDisplayDate(getCurrentDate())` which always returns a real date.
- **Commits feed showing today's commits on historical dates** — `loadCommits()` now sends `since`/`until` derived from the selected date. Feed shows commits for the navigated day.
- **Authors/hot-files using current week on historical dates** — `loadAuthors()` and `loadHotFiles()` now use `getWeekRange(getCurrentDate())` around the selected date.
- **Weekly digest showing single date instead of range** — weekly digest header now renders "13 abr – 19 abr" using `getWeekRange()`.
- **Mini-calendar chips empty on fresh install** — `loadDigestHistory()` now fetches from `/api/timeline/commit-days` (real git activity) instead of only cached digest dates.
- **`navigateDay()` UTC midnight bug** — `new Date(dateStr)` parsed `"2026-04-16"` as UTC midnight, shifting to April 15 in UTC-negative timezones. Fixed to use local date constructor.
- **Migration 3 (`_mig_3_utc_to_local`)** — re-converts existing UTC timestamps (`+00:00`) in `git_commits` to local naive format, fixing date boundary mismatches.

### Changed
- **LLM policy for historical dates** — dates prior to the current Monday no longer auto-trigger Ollama on navigation. L3 narrative is generated only on explicit "Regenerar" click. `allow_llm` parameter propagated through `DigestEngine.get_daily_digest()` and `get_weekly_digest()`.
- **`max_tokens` daily** — increased from 800 → 1000 to prevent truncation of the "Perspectiva" section on high-activity days (26+ commits, 8+ PRs).
- **Digest collapsed preview** — from 120px (~3 lines) to 320px (~12 lines).
- **`renderDigest()` architecture** — function now only handles stats rendering. Text, badge, technical summary, and collapse state are handled exclusively in `loadDailyDigest()` / `loadWeeklyDigest()`.
- **Version bump** — `pyproject.toml` and `README.md` updated to 1.4.0.
- **MCP Setup docs** — README now correctly references `~/.claude/.mcp.json` (not `settings.json`) for global MCP config.

---

## [1.3.0] — 2026-04-17

### Added
- **Digest date navigation** — `← Ayer` / `Mañana →` / `Hoy` buttons and date picker on Code Timeline. Navigate historical digests by date without reloading the page.
- **Mini-calendar digest history** — shows last 14 cached digests as clickable day chips with L2/L3 level badge. Clicking loads that day's digest instantly.
- **`/api/timeline/digest-history` endpoint** — returns list of cached digest dates, periods, and levels for the mini-calendar.
- **`list_cached_digests()` in GitStore** — queries `daily_digests` table and returns dates with digest level for display.
- **Programmatic technical summary** — `render_technical_summary()` in `template.py` produces a data-driven block below the L3 narrative: commit/author/LOC metrics, PRs merged with titles, issues opened/closed, contributor percentages, top 5 hot files, active branches. Not LLM-generated — always accurate.
- **Continuity context for daily digests** — `DigestEngine._build_continuity_context()` computes previous day's commits, merged PRs, and opened/closed issues, plus stale issues open >3 days. Context is passed to `generate_daily_narrative()` → `_build_daily_prompt()`, giving the LLM temporal awareness across days.
- **Branch data migration** — `_mig_2_extract_branches()` (versioned migration #2) parses existing merge commit messages to extract branch names. Patterns: `Merge pull request #N from owner/branch`, `Merge branch 'name'/"name"`. Only processes `is_merge=1` commits to avoid false positives. Tracked in `schema_migrations` table — runs exactly once per DB.

### Fixed
- **Routing bug: `digest-history` unreachable** — `startswith("/api/timeline/digest")` intercepted `/api/timeline/digest-history` before it could be matched. Fixed by reordering routes: `digest-history` now matches before `digest`.
- **`is_available()` blocks L3** — `OllamaCloudClient.is_available()` did `GET /api` which returns 404, causing all digests to fall back to L2. Removed the `is_available()` guard in `llm.py`; `chat()` is already fully defensive (never raises, returns None on any failure).
- **Timestamp timezone bug** — git commits stored with local timezone (e.g. `-06:00`) were mismatched by SQLite string comparison in date range queries. Fixed by normalizing all timestamps to UTC at ingest (`_normalize_timestamp()` in GitHarvester). `_mig_1_normalize_timestamps()` (versioned migration #1) converts existing data — runs exactly once, tracked in `schema_migrations`.
- **Template early return on 0 commits** — `render_daily()` returned "No hubo actividad" when `commits == 0`, ignoring real GitHub activity (PRs merged, issues opened). Now checks `has_activity` across commits + PRs + issues before early-returning.
- **Weekly digest hidden 5 of 7 days** — `loadWeeklyDigest()` only ran on Monday (day 1) and Friday (day 5). Removed the day restriction; weekly digest is now visible every day.
- **`today` stale when browser left open overnight** — `today` was computed once at page load. Now recalculated via `getToday()` on each polling cycle.

### Changed
- **L3 narrative length** — `max_tokens` increased from 500 → 800 (daily) and 700 → 1200 (weekly). System prompts updated to request 4-section structured analysis (daily) and 6-section weekly balance with explicit word limits (500 daily, 800 weekly).
- **Digest layout** — digest content wrapped in `.digest-content` container with `max-width: 720px` centered, `line-height: 1.8`, `letter-spacing: 0.01em`. Improved readability on wide screens.
- **Collapsible digests** — digest narrative sections collapse to 320px preview with gradient fade and "Expandir"/"Contraer" toggle. Technical summary always visible without expanding.
- **`generate_daily_narrative()`** — now accepts `context` keyword argument and passes it through to `_build_daily_prompt()`.
- `pyproject.toml` version bumped to 1.3.0.
- `README.md` version reference updated to 1.3.0.

---

## [1.2.0] — 2026-04-16

### Added
- **Git repository management** — `mool repo add/list/remove` CLI subcommands. Registers repos in `~/.moolmesh/config.toml`, ingests 14 days of commit history on add.
- **TOML configuration** — `~/.moolmesh/config.toml` for repos, GitHub token, Ollama settings, github_handle. Reads with `tomllib`, writes with manual serializer.
- **GitStore** — `~/.moolmesh/github.db` SQLite database with 9 tables: repos, git_refs, git_commits, commit_files, github_issues, github_milestones, github_project_items, daily_digests, api_cache. WAL mode, foreign key cascades, threading.Lock.
- **GitHarvester** — daemon thread polling registered repos every 120s. Runs `git fetch --all`, compares refs, ingests new commits with numstat file stats. Pushes to SSE buffer.
- **GitHubHarvester** — 3 daemon threads polling GitHub API: issues/PRs every 15s (REST + ETags), milestones every 60s, Projects v2 every 60s (GraphQL). Config cached with 60s TTL.
- **GitHubClient** — zero-dependency HTTP client using `urllib.request`. REST with ETags (304 = free), GraphQL for Projects v2. Rate limit tracking.
- **OllamaCloudClient** — zero-dependency client for Ollama Cloud API. Bearer token auth, 30s timeout. Never raises — returns None on any failure.
- **Project Pulse page** (`/projects`) — PR pipeline kanban (draft → review → approved → merged → closed), issues list with labels, milestones with progress bars, Project v2 board. Live polling. Spanish UI.
- **Code Timeline page** (`/timeline`) — daily/weekly digests, commit feed with author avatars, author stats bar chart, hot files table. Regenerate button for digests. Spanish UI.
- **Digest engine** — 3-level pipeline: L1 SQL stats (always), L2 Spanish text template (always), L3 LLM narrative via Ollama Cloud (optional). Cached in github.db. `force_refresh` parameter to regenerate.
- **SessionCommitLinker** — correlates commits with AI sessions: Co-Author detection, issue refs (`#42`, `fixes #45`), timestamp proximity (10min window). `run_batch()` persists results to SQLite.
- **Navigation** — unified nav bar across all 4 pages: Sesiones AI, Analytics, Project Pulse, Code Timeline.
- **`git_utils.py`** — subprocess wrappers: `is_git_repo`, `get_remote_url`, `parse_github_remote` (SSH + HTTPS), `git_fetch`, `get_remote_refs`, `git_log_range`, `git_log_since`. All with timeouts and exception safety.
- 9 new API endpoints: `/api/repos`, `/api/github/{issues,prs,milestones,project-board}`, `/api/timeline/{commits,authors,hot-files,digest,pending}`.
- 93 new tests (331 total) across 10 new test files.

### Fixed
- **Query param validation** — all API handlers use `_parse_int()` helper with try/except. Invalid params (e.g., `?repo_id=abc`) return defaults instead of 500 errors.
- **Digest fallback `until` parameter** — server-side L1 stats fallback now passes `until` to `get_author_stats()` and `get_hot_files()`, preventing unbounded date ranges.
- **Token preservation** — `_serialize_toml()` now writes actual token/api_key values instead of hardcoded empty strings. `save_config()` no longer erases secrets on `repo add/remove`.
- **Labels JSON parse crash** — `projects.html` `renderIssues()` now handles both array (from parsed backend) and JSON string formats via `Array.isArray()` check.
- **github_handle deduplication** — removed duplicate `handle` field from `[github]` TOML section. Single source of truth in `[user].github_handle`.
- **SSE buffer falsy check** — harvesters use `is not None` instead of truthiness check for empty deque (which is falsy).
- **Dead code cleanup** — removed redundant JSON parsing in `_serve_timeline_pending` (assignees already parsed by `get_issues()`).
- **Config I/O reduction** — `GitHubHarvester._poll_all_repos()` caches config with 60s TTL instead of reading TOML from disk on every 15s tick.
- **Correlation persistence** — `run_batch()` now calls `update_commit_correlations()` to persist `ai_assisted` and `session_id` in SQLite.
- **`get_author_stats()` and `get_hot_files()` date bounds** — added optional `until` parameter to both methods for accurate historical digest stats.

### Changed
- `pyproject.toml` version bumped to 1.2.0.
- `DashboardServer.__init__` initializes `digest_engine` and `ollama_client` to None before the `if config.repos:` block, preventing AttributeError when no repos are configured.
- `get_issues()` and `get_pr_pipeline()` now parse `assignees` and `labels` from JSON strings to Python lists in the SQLite read path.
- `renderMarkdown()` — zero-dependency regex-based markdown renderer replaces the non-existent `marked.parse()` CDN dependency.
- L3 narrative deduplication — `digestNarrative` element hidden to prevent showing the same text twice.

---

## [1.1.0] — 2026-04-11

### Added
- **Unified Harvester pattern** — single loop per provider: discover -> read offset from SQLite -> parse with chunk-and-tail -> store_with_offset() atomically -> push to SSE deque -> sleep -> repeat. Eliminates 5 redundant code paths (queue dispatcher, gap_fill, backfill, _find_safe_offset, per-session timestamp scanning).
- **Transactional offsets** — `store_with_offset()` inserts events and updates file offset in a single `BEGIN IMMEDIATE` transaction. Exactly-once semantics with crash safety.
- **Content fingerprint tracking** — `file_registry` table uses SHA-256 of first 1KB to identify files regardless of path or inode changes. Replaces path-based offset tracking.
- **SSE reconnection without event loss** — stream includes `id:` field (SQLite autoincrement IDs). Browser sends `Last-Event-ID` on reconnect, server replays via `load_since_id()`. `retry:3000` directive for automatic reconnection.
- **Snapshot+stream initialization** — `/api/recent` returns `{events, max_id}`. Client opens SSE with `?last_id=max_id`. Zero-gap guarantee on page load.
- **`collections.deque` SSE buffer** — replaces `queue.Queue`. O(1) append/popleft, auto-discards oldest at maxlen=1000. CPython GIL-atomic operations.
- **`load_since_id()`** — `SELECT * FROM events WHERE id > ? ORDER BY id ASC` for SSE replay.
- **`get_max_id()`** — `SELECT MAX(id)` for snapshot+stream pattern.
- 32 new tests (238 total).

### Fixed
- **Critical: `_broadcast_sse` deque desync** — seen-counter grew past `deque.maxlen`, causing `current_len > seen` to become permanently False after 1000 events. Replaced with `popleft()` consumption pattern.
- **SSE event loss on reconnect** — previously, reconnecting clients received only new events, losing anything that happened during the disconnect. Now replays from SQLite.

### Removed
- `queue.Queue` event dispatcher and `_dispatch_events()` thread — replaced by deque + popleft.
- `gap_fill()` and `backfill()` active logic — now no-op stubs. Harvesters handle this automatically.
- `_find_safe_offset()` per-watcher method — replaced by SQLite `file_registry` offsets.
- `get_last_timestamp_per_session()` — replaced by per-file fingerprint offsets.
- Per-session timestamp scanning in all 3 watchers — ~120 LOC removed.

### Changed
- `BaseWatcher` renamed to `BaseHarvester` (alias kept for backwards compat).
- Watchers receive `(store, sse_buffer)` instead of `(event_queue)`.
- `store_with_offset()` returns `list[dict]` with assigned SQLite IDs (individual INSERT to capture `lastrowid`). Duplicates excluded from return value.
- `load_recent()` includes `id` field in returned dicts.
- `/api/events` accepts `?last_id=` query parameter and `Last-Event-ID` header.
- SSE stream emits `id:`, `retry:3000`, and 20s keepalive comments.
- `backfill.py` reduced to no-op stub (23 LOC).
- Net reduction: ~620 LOC removed across the codebase.

---

## [1.0.0] — 2026-04-09

### Added
- **Fingerprint deduplication** — events are deduplicated by MD5 hash of (provider, session_id, timestamp, event_type, summary). `backfill --full` is now idempotent and safe to re-run.
- **Partial unique index** — `CREATE UNIQUE INDEX ... WHERE fingerprint IS NOT NULL` allows migrated events (NULL fingerprint) to coexist without conflicts.
- **Automatic schema migration** — databases from v0.5.0 are transparently migrated on first startup. No manual steps required.
- **Startup gap prevention** — watchers calculate read offset by scanning JSONL for the last known event timestamp from the database. A second gap-fill pass after watcher startup acts as a safety net for events written during the restart window.
- **`_find_safe_offset()` method** — all 3 watchers scan files to find the first line newer than the last known database timestamp, ensuring no events are lost between gap-fill and watcher startup.
- **Per-session offset calculation** — `get_last_timestamp_per_session(provider)` returns the last known timestamp per session instead of a single global max. Each watcher extracts the `session_id` from each JSONL file and uses its specific timestamp. Sessions not yet in the database start from offset 0 (fingerprint dedup prevents duplicates).
- **Qwen parser/adapter tests** — 13 parser tests + 14 adapter tests with real JSONL fixtures.
- **Dashboard API tests** — 9 tests covering all HTTP endpoints (stats, recent, sessions, tools, analytics, db-stats, history).
- **Batch reporter tests** — 7 tests for `_safe_dirname`, `_filter_by_time`, and `load_project_messages`.
- **Watcher reactivation tests** — 3 tests verifying offset preservation across idle periods.
- **Watcher startup gap tests** — 4 tests verifying `_find_safe_offset()` calculates correct byte offsets.
- **Per-session offset tests** — 2 tests verifying independent offsets per session and fallback for unknown sessions.
- **Concurrency test** — verifies CodexParser `parse_file()` is thread-safe with shared instances.
- **LICENSE file** — MIT license added to project root.
- 54 new tests (206 total).

### Fixed
- **Critical: watcher startup gap** — on dashboard restart, watchers started at EOF (`f.stat().st_size`), silently losing all events between the last gap-fill and the current file size. Now watchers scan the JSONL to find the correct byte offset based on the last known timestamp from the EventStore. A second gap-fill pass captures events written during the restart window.
- **Critical: per-session offset** — `_find_safe_offset()` used a single global timestamp per provider (the max across all sessions). Sessions with older timestamps got offset=EOF, making them invisible in the Live Feed. Now uses per-session timestamps from `get_last_timestamp_per_session()`.
- **Critical: watcher stops detecting after 4h idle** — `_rescan_new_files()` deleted file offsets when unregistering stale files, causing events to be lost when the file became active again. Now preserves offsets and processes pending changes before unregistering. Affects all platforms, most visible on Linux.
- **CodexParser thread safety** — `parse_file()` now uses local context instead of shared `_session_ctx`, preventing cross-contamination in parallel batch reports.
- **Fingerprint mismatch in migration** — migration originally generated SQL-based fingerprints incompatible with the Python MD5 formula. Fixed to use NULL for migrated events with a partial unique index.
- **`query()` ordering** — `/api/history` endpoint used `ORDER BY id DESC` (insertion order) instead of `ORDER BY timestamp DESC` (chronological). Fixed to match `load_recent()`.
- **`load_recent()` ordering** — changed from `ORDER BY id DESC` to `ORDER BY timestamp DESC`. After backfill, events appeared out of chronological order in the Live Feed.
- **ConnectionResetError spam** — browser SSE disconnects no longer flood the server console.

### Changed
- Schema: `fingerprint TEXT UNIQUE` column replaced by `fingerprint TEXT` + partial unique index.
- `_rescan_new_files()` uses `_find_safe_offset()` with per-session timestamps for newly discovered mid-session files instead of defaulting to EOF.
- `_watch_loop()` and `_rescan_new_files()` use `_session_timestamps` (per-session) instead of `_last_known_ts` (global).
- Stale offset cleanup only triggers when dict exceeds 200 entries and files are >24h old.

---

## [0.5.0] — 2026-04-08

### Added
- **Historical backfill** — new `mool backfill` command imports all historical JSONL data into the EventStore. `--full` flag for complete import, default mode does gap-fill only.
- **Automatic gap-fill on startup** — dashboard detects and imports events that occurred while it was offline. No manual intervention needed.
- **EventStore methods** — `get_last_timestamp_per_provider()` and `has_events()` for backfill coordination.
- **fd limit safety net** — `resource.setrlimit(RLIMIT_NOFILE, 4096)` at CLI startup (macOS defaults to 256).
- **Watcher recency filter** — all 3 watchers only monitor files modified in the last 4 hours, with automatic unregistration of stale files.
- 12 new tests (152 total): 3 concurrency, 5 watcher filtering, 3 backfill, 1 fd limit.

### Fixed
- **Critical: SQLite fd leak** — `ThreadingHTTPServer` created orphan SQLite connections via `threading.local()`, exhausting 256 fd limit in ~60 seconds with analytics page open. Replaced with single shared connection + `threading.Lock()`.
- **Watcher fd waste** — kqueue registered 132 JSONL files but only 3 were active. Now watches only recent files (reduced to 3-5 fds).
- **Analytics timezone bug** — "Today" filter used UTC midnight which in UTC-negative timezones meant filtering for tomorrow's date. Fixed to use local time.

### Changed
- Codex watcher filter tightened from `_MAX_AGE_DAYS=7` to `_MAX_AGE_HOURS=4`.
- `_rescan_new_files()` in all watchers now unregisters inactive files (previously only added new ones, fd count grew monotonically).

---

## [0.3.0-beta] — 2026-04-07

### Added
- **Linux support** — `PollingWatcher` as cross-platform fallback when `kqueue` is unavailable. Factory `create_file_watcher()` auto-selects.
- **Codex system prompt detection** — `_is_system_prompt()` filters `<permissions>`, `<skills_instructions>`, `<environment_context>` XML tags and `developer` role from QA pairs.
- **`watched_count` property** — public property on all watchers, replacing direct `_kq` access.
- README documentation aligned with actual CLI behavior.

### Fixed
- Codex adapter no longer classifies system prompts as user messages.

---

## [0.2.0] — 2026-04-05

### Added
- **Analytics dashboard** — `/analytics` page with charts: tokens by provider, event types, hourly activity, top tools, top projects, models.
- **EventStore** — SQLite persistence for dashboard events (`~/.moolmesh/events.db`).
- **Batch reports** — `mool report` generates Markdown analysis per project with full/week/day time windows.
- **Export Reports button** — trigger report generation from analytics page.
- **Session tracking** — `SessionTracker` with per-project stats, tool histogram, provider tokens.
- **Multi-provider watchers** — Codex and Qwen watchers alongside Claude.

---

## [0.1.0] — 2026-03-28

### Added
- Initial release.
- **Claude Code parser** — JSONL parser with incremental reading, content block extraction, usage parsing.
- **Claude Code adapter** — converts entries to `UnifiedMessage` and `UnifiedEvent`.
- **Project discovery** — auto-discovers Claude, Codex, Qwen session directories.
- **Live dashboard** — HTTP + SSE real-time event feed with dark theme.
- **kqueue watcher** — macOS file monitoring for instant event detection.
- **CLI** — `mool dashboard`, `mool discover` commands.
- Unified data model: `Provider`, `MessageRole`, `TokenUsage`, `ToolCall`, `UnifiedMessage`, `UnifiedEvent`.
