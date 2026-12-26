# GitHub coordination data — contract `coordination.v1`

Contract version: **1.1** (`COORDINATION_CONTRACT_VERSION` in
`hub/cache/git_store.py`). It covers the data MoolMesh keeps in `github.db`
for the coordination layer: complete Projects v2 boards (repo-linked and
owner-level), references extracted from issue/PR text and GitHub status
history (REST timeline, GraphQL Project status events and option-field poll
diffs). The schema changes are **github.db migrations 9, 10, 11, 12, 13 and
14**, all additive. Migration 9 adds one nullable column (`project_id` on
`github_project_items`) and five new tables; migration 10 adds the per-element
hierarchy marker table (`github_issue_hierarchy_sync`) and a `status` column
on `github_issue_event_sync` (existing rows keep `synced`); migration 11 adds
`gone_reason` and `gone_at` to `github_issue_event_sync` (why and when an
element was marked gone) and `reason` to `github_issue_hierarchy_sync` (empty
when the read succeeded, `not_found` when GitHub did not return the issue);
migration 12 adds `content_repo` to `github_project_items` (owner/repo of the
card's content), `project_id` and `source` to `github_issue_events` (board
project and provenance `timeline`/`graphql`/`diff`; existing rows default to
`timeline`/empty) and `status_fetched_at` to `github_issue_event_sync` (the
GraphQL status-history marker); migration 13 adds `read_failures`,
`last_read_error`, `last_failure_at` and `last_read_ok_at` to
`github_projects` (board read-failure state); migration 14 adds
`project_updated_at` to `github_projects` (last board `ProjectV2.updatedAt`
seen on a full card read). No existing column is dropped or renamed, no
existing row is rewritten, and the readers that existed before
them (dashboard, MCP, `mool snapshot export`) keep their exact shape and bytes.

Everything is **read-only observation**: MoolMesh calls GitHub only with GET
and GraphQL queries, never writes to GitHub.

**MoolMesh as a coordination data source.** MoolMesh can serve as the local,
read-only coordination data source for an external consumer (for example a
sentinel running elsewhere): it keeps this dataset in `github.db` and exposes
it through `mool activity export` (`activity.v1` 1.1) and the read-only MCP
tools of §6, under this contract. Everything that spends extra GitHub quota or
disk is **off by default** (`[github] board_fields`, `status_history`,
`references` and `remote_commits`); with the defaults the daemon keeps the
1.39.1 Projects lite read and asks GitHub for the same or fewer requests than
1.39.1. The complete dataset is enabled per feature (see Configuration and
each section below).

## Configuration

```toml
# ~/.moolmesh/config.toml
[github]
# Coordination data: all opt-in and off by default (criterion B)
board_fields = false                   # complete Projects v2 boards: typed fields, owner-level, content_repo (default false)
status_history = false                 # REST timeline + GraphQL status history + option-field diffs (default false)
references = false                     # references from title/body/comments + comments poll + hierarchy (default false)
remote_commits = false                 # default-branch commits of remote repos (default false)
reference_patterns = ["TKT#\\d+", "ACME-\\d+"]
project_interval_seconds = 60          # Projects poll cadence (default 60)
project_full_refresh_minutes = 30      # safety full card read (default 30; 0 disables)
issues_interval_seconds = 60           # issues/PRs poll cadence (default 60)
milestones_interval_seconds = 60       # milestones poll cadence (default 60)
min_remaining = 0                      # pause REST below this quota (0 = never)
```

**Coordination opt-ins (default off).** A user with the default config asks for
the same or fewer GitHub requests than 1.39.1: with the three options off the
daemon reads Projects in the 1.39.1 lite shape (repo-linked boards only,
`Status` among the first 10 `fieldValues`, no typed fields or `content_repo`),
requests no comments, hierarchy, timeline or GraphQL status history, writes no
references, events or sync markers, and `repo sync --all` does not backfill
references or hierarchy. The quota fixes of §1 and §7 (repo list cache,
per-cycle dedupe, ETag/pagination cutoff, GraphQL guard) stay active. For the
sentinel, enable all three:

```toml
[github]
board_fields = true     # full boards: typed fields, owner-level boards, content_repo, diffs
status_history = true   # timeline REST + GraphQL status + diffs; backfill-issue-events is still manual
references = true       # title/body/comment references + comments poll + parent/sub-issue hierarchy
```

- `board_fields = true` — full Projects v2 boards (§1): every field with its
  type, owner-level boards, `content_repo` and removed-card pruning. The
  batched `ProjectV2.updatedAt` skip and the periodic safety full read apply
  to both this read and the default lite read. Cost with boards: ~1 pt/cycle
  for the `updatedAt` batch plus ~6 pts/h per repo list (cached 10 min) plus
  changed cards; scenario of 50 repos and 22 boards: ~586–610 points/h. Off:
  the 1.39.1 lite read (deduped across linked repos, lists cached 10 min,
  unchanged boards skipped by `updatedAt`), no owner-level discovery, no
  typed fields.
- `status_history = true` — status history (§3): REST timeline per new/updated
  element (at most 20/poll per repo), GraphQL `Status` history, poll diffs of
  option fields, `github_issue_events`/`github_issue_event_sync`. The manual
  `mool repo backfill-issue-events` command never runs by itself. Off: no
  timeline/status reads, no diffs, no events; the command stays available.
  Option-field diffs need `board_fields = true` too (the lite read has no
  typed fields); without it only timeline/GraphQL events are recorded.
- `references = true` — references and comments (§2): references from the full
  title/body before truncation, comments poll (ETag) and parent/sub-issue
  hierarchy (50 issues/poll per repo); `repo sync --all` backfills them. Off:
  no references/comments/hierarchy are requested, stored or backfilled.
- `remote_commits = true` — commits of clone-less remote repos (§5).

`[github] reference_patterns` is a list of Python regular expressions for
external codes (tickets of another tracker, internal codes, …) that are
extracted from issues and PRs when `references = true`. Nothing is hardcoded:
with the key absent or empty, no `external` references are produced. Invalid
regexes are ignored with a warning in the log (`reference_patterns: patrón
inválido …`). The key is written only when non-empty; a config without it does
not change on save.

`[github] project_interval_seconds` sets the Projects poll cadence in seconds
(default `60`, the same as before; values `<= 0` or non-numeric fall back to
60). `[github] project_full_refresh_minutes` sets the safety full card read
interval in minutes (default `30`; `0` disables the periodic full read and
relies only on the `updatedAt` check; applies to both the lite and the
`board_fields = true` reads).
`[github] issues_interval_seconds` (default `60`, was `15`) and
`[github] milestones_interval_seconds` (default `60`) set the REST poll
cadences. `[github] min_remaining` (default `0`, never pause) is the REST quota
floor described in §7. All keys are optional and are written by `save_config`
only when they differ from their defaults (`board_fields`, `status_history`,
`references` and `remote_commits` only when `true`).

## 1. Complete Projects v2 boards

**Opt-in:** enabled with `[github] board_fields = true` (default `false`). Off, the daemon keeps the 1.39.1 lite read: repo-linked boards only, `Status` among the first 10 `fieldValues`, no typed fields or `content_repo`, no owner-level discovery and no pruning. The batched `updatedAt` skip and the periodic safety full read apply to both the lite and the full read (the lite read adds nothing else).

### What is read

- `projectsV2` is queried with `first: 100` and paginated until
  `pageInfo.hasNextPage` is false (it was capped at 10 projects). A page with
  `hasNextPage: true` and a missing or repeated cursor makes the list
  incomplete (`None`), so nothing is pruned.
- Each card's `fieldValues` is queried with `first: 100` and paginated per item
  (`node(id:) { ... on ProjectV2Item { fieldValues(first: 100, after:) } }`)
  when `hasNextPage` is true.
- `GitHubClient.get_project_items(project_id, after)` still returns
  `(items, end_cursor, has_next)`; each item keeps its old keys and adds
  `fields: [{name, type, value, ...}]`. A `node` that is `null`, empty or
  without a valid `items`/`fieldValues` connection, and an items or
  `fieldValues` page with `hasNextPage: true` and a missing or repeated cursor,
  are failed reads (`(None, None, False)`): the previous board is kept and the
  failure is logged.
- Every field value is kept with its type: `single_select` (name, the
  `Status` field is mirrored as the card's `status`), `iteration` (title,
  iteration id, start date, duration), `date` (ISO date), `number` (number) and
  `text` (text). `hide_project_names` masks visible board/repo/owner labels in
  the read surfaces, not the contents of a `text` field (free text may name a
  client); the data stays in the local `github.db`.
- `GitHubClient.get_project_by_owner_number(owner, number)` resolves a Project
  v2 from its URL (`github.com/orgs/<owner>/projects/<number>` or
  `github.com/users/<owner>/projects/<number>`), trying the organization and
  the user field of the same GraphQL query; `allow_partial` lets the half that
  is not the owner type resolve to null.
- `GitHubClient.get_owner_projects_v2(owner)` lists every Projects v2 owned by
  an organization or user (`organization(login).projectsV2` and
  `user(login).projectsV2`, `first: 100`, paginated with `pageInfo`/`after`),
  including boards not linked to any repository. Both holders are asked in
  one query with `allow_partial` (the wrong owner type resolves to null); a
  failed page or a missing/repeated cursor returns `None` so nothing is
  pruned. The harvester discovers them for every repo owner once per 10 min
  (`OWNER_PROJECTS_TTL` = 600 s; a failed list retries after 60 s) and
  attaches an unlinked owner project to its home repo (the first repo that
  polls it; a project linked to several repos uses its lowest linked
  `repo_id`), polling its cards once instead of once per repo.
- **One board, one card read per cycle.** Discovery for every repo runs
  first; the projects of the cycle are deduplicated by `project_id`, so a
  board linked to several repos is paginated once (`get_project_items`) and
  its cards are stored under every linked repo copy (they are associated to
  each repo linked in `github_projects`). Only the home copy (lowest linked
  `repo_id`) emits the option-field diff events; the other copies never
  duplicate them.
- **Skip unchanged boards (`updatedAt`), in both reads.** Before paginating any `items`, the
  harvester runs one cheap batched query per token with
  `nodes(ids: [...]) { ... on ProjectV2 { id updatedAt } }` (up to 100 ids per
  query; `GitHubClient.get_projects_updated_at`), measured at **1 point** for
  all 22 boards (`nodeCount: 22`). If the board's `updatedAt` equals the
  `project_updated_at` stored by its last complete card read (migration 14),
  its cards are not read (the lite read stores the same baseline and
  `last_read_ok_at`); a missing id, a failed batched check, a board with
  read failures, a board with a newly linked repo copy, or a board without
  baseline forces a read. `ProjectV2.updatedAt` was verified read-only
  against GitHub for the 22 boards of the local database copy: the 16 boards
  with known `status_changed` history all had `updatedAt` at or after their
  last `status_changed` within the 2 s timestamp granularity (10 later, 1 one
  second later, 4 one second before and 1 two seconds before — none older),
  and the latest two events matched the live issue timeline `createdAt`, so
  moving a card between columns (a `Status` field edit) advances `updatedAt`;
  the other 6 boards also had fresh `updatedAt` values. Edits of other fields
  are not present in that history; the 30-minute safety full read covers any
  of them that did not advance `updatedAt`.
- **Periodic safety full read.** Independently of `updatedAt`, every board is
  read completely every `[github] project_full_refresh_minutes` (default 30
  minutes; tracked by `last_read_ok_at`; `0` disables it; applies to the lite
  and full reads), so a signal that
  GitHub did not advance (or a missed field edit) is caught within that
  window. A failed or incomplete full read still keeps the previous cards and
  counts the failure as before.
- Each card's content repository (`Issue.repository.nameWithOwner` /
  `PullRequest.repository.nameWithOwner`) is read as `content_repo` and stored
  on `github_project_items`; cards from cross-repo content keep their content
  identity instead of being attributed to the board's repo.
- **GraphQL quota and failed board reads.** Projects polling is the largest
  consumer of GitHub's 5,000-point/hour GraphQL budget. With the previous
  design (per-repo lists cached 10 min, every board's cards read every 60 s,
  a board linked to several repos read once per linked repo) the W2 scenario
  of 50 repos and 22 boards cost **7,200 points/hour** at a 60 s cycle
  (3,000 repo lists + 300 owner lists + 6,600 for 55 card pages × 2 points);
  at the measured ~17 sweeps/hour cadence that was **~2,300–2,700
  points/hour**, still a large share of the token shared with `:5200`.
  Repo-linked project lists are cached per repo for 10 min
  (`REPO_PROJECTS_TTL`; a failed list retries on the next cycle), owner-level
  lists for 10 min (`OWNER_PROJECTS_TTL`, errors 60 s), each board is read
  once per cycle instead of once per linked repo, unchanged boards are
  skipped by the 1-point `updatedAt` check, and a full read is forced every
  30 min. Measured read-only costs with `rateLimit(dryRun: true)`:
  `repository.projectsV2` **1**, `organization/user.projectsV2` **1**,
  `nodes(ids: [22]) { updatedAt }` **1** (`nodeCount: 22`), one `items` page
  **2** (`nodeCount: 10,600`), status history **1**.
  **Cost after** in the same 50-repo / 22-board scenario at the default 60 s
  cycle (~60 cycles/hour): repo lists 50 × 6 = 300/h; owner lists 5 × 6 =
  30/h; `updatedAt` check 1 × 60 = 60/h; periodic full read 2/h × 49 card
  page calls (48 unique card pages plus an empty board, 2 points each) = 196/h
  (or 220/h with W2's 55-page figure) → **~586–610 points/hour**, under 800
  with headroom for changed boards (the first cycle after the upgrade/deploy
  reads every board once: 49 calls ≈ 98 points).
  A changed board adds only its own pages when its `updatedAt` moves; with
  `project_interval_seconds = 900` (a 15-minute cadence) the same scenario
  costs ~**444 points/hour** (200 repo lists + 20 owner lists + 4 `updatedAt` + 220
  full refresh).
  `GitHubClient.graphql` detects GraphQL `RATE_LIMIT` errors and a
  `remaining: 0` header per token, remembers the reset time
  (`graphql_blocked_seconds`, `graphql_remaining`, `graphql_last_error`, no
  token ever logged), returns `None` without making more requests until the
  reset, and logs the cause once; the projects loop waits for the reset
  instead of retrying every board every minute and honors
  `[github] project_interval_seconds`. Every failed or incomplete board read
  increments `read_failures`, stores the reason and time (`last_read_error`,
  `last_failure_at`) on the project's `github_projects` rows and keeps the
  previous cards; a complete read resets the counter and records
  `last_read_ok_at` and `project_updated_at`. `activity.v1` exports this as
  `freshness.boards` plus a note, leaving `freshness.complete` untouched.

### Tables

| Table | Columns | Notes |
|---|---|---|
| `github_projects` | `repo_id`, `project_id`, `owner`, `number`, `title`, `synced_at`, **`read_failures` INTEGER NOT NULL DEFAULT 0**, **`last_read_error` TEXT NOT NULL DEFAULT ''**, **`last_failure_at` TEXT**, **`last_read_ok_at` TEXT**, **`project_updated_at` TEXT**; PK `(repo_id, project_id)` | Projects linked to each repo plus owner-level projects attached to their home repo. `GitStore.find_project_by_owner_number(owner, number)` searches by owner (organization or user, case-insensitive) and number; `list_projects(repo_id)` lists a repo's projects; `get_project_home(project_id)` returns the lowest linked `repo_id`; `get_project_links(project_id)` returns every linked repo copy with its failure/read state; `record_project_read_failure`/`record_project_read_success`, `get_project_read_state` and `list_failed_projects` manage the migration-13 read-failure state (`record_project_read_success` also stores `project_updated_at`, migration 14); `has_project_items`/`copy_project_items` copy cards between linked repos when a skipped board gains a copy. `upsert_projects` preserves that state. |
| `github_project_items` | old columns + **`project_id` TEXT NULL** + **`content_repo` TEXT NOT NULL DEFAULT ''** | The existing board read (`get_project_board`, `/api/github/board`) is unchanged: same keys, same grouping by `status`. `project_id` is `NULL` on rows from before migration 9; those legacy rows are pruned only after a complete, successful read of every project of the repo. `content_repo` is the `owner/repo` of the card's content (`''` for drafts and rows from before migration 12). |
| `github_project_item_fields` | `repo_id`, `item_id`, `project_id`, `field_name`, `field_type`, `value`, `date_value`, `number_value`, `detail_json`; PK `(repo_id, item_id, field_name)` | One row per field of each card. `field_type` is `single_select`, `iteration`, `date`, `number` or `text`. Date fields fill `date_value` (ISO date) and `value`; number fields fill `number_value` and `value`; iteration details (`iteration_id`, `start_date`, `duration`) go in `detail_json`. Deleted with its card (`ON DELETE CASCADE`). |

`GitStore.list_project_items(repo_id)` reads cards with all their fields for
callers that want the full model.

### Removed cards

Each project poll calls `upsert_project_items(..., prune=True,
project_ids=[project_id])`: cards that were on the board before and are absent
from this read are deleted from `github_project_items` (and their field rows).
The existing dashboard/MCP board therefore stops showing them. **History is
not deleted**: `github_issue_events` (section 3) is an independent table.
Pruning only happens after a complete read of that project's cards: if any
page of items or of an item's `fieldValues` fails, or if pagination cannot
continue, that project's previous cards are kept as is (an incomplete project
is never pruned). Legacy cards with `project_id IS NULL` (from before
migration 9) are pruned only once every project of the repo was read
completely and correctly; if any project of the repo fails, a partial read
keeps them too.

## 2. References extracted before truncating the body

**Opt-in:** enabled with `[github] references = true` (default `false`). Off, no references, comments, hierarchy reads or backfill are requested or stored.

The `github_issues.body` column still stores the body truncated to 500
characters (unchanged). References are extracted from the **full** title,
body and comments **before** that truncation (and from the API for
parent/sub-issue links) into `github_references`:

| Column | Meaning |
|---|---|
| `repo_id` | Repo the source element belongs to. |
| `source_number` | Issue or PR number the reference appears in (or whose hierarchy it is). |
| `source_field` | `title`, `body`, `comment` or `api` (sub-issue/parent from GitHub, never from text). |
| `source_id` | Comment id for `comment`; empty for the other fields. |
| `ref_type` | `issue`, `cross_repo`, `url`, `closing`, `external`, `sub_issue` or `parent`. |
| `target_repo` | Qualified `owner/repo`; relative references (`#12`) are qualified with the source repo, external codes leave it empty. |
| `target_number` | Target issue/PR number; `0` for external codes. |
| `target_code` | Matched external code (e.g. `ACME-42`); empty otherwise. |

Extraction rules (`hub/integrations/references.py`):

- `#123` → `issue` (relative to the repo it appears in);
- `owner/repo#123` → `cross_repo`;
- `https://github.com/owner/repo/issues/123` and `.../pull/123` → `url`;
- closing keywords `close`, `closes`, `closed`, `fix`, `fixes`, `fixed`,
  `resolve`, `resolves`, `resolved` (case-insensitive, optional `:` and
  optional `owner/repo`) followed by `#n` → `closing`; the plain `#n` inside
  the same phrase is not stored twice;
- each configured `[github] reference_patterns` match → `external`;
- parent and sub-issues → `parent` / `sub_issue` with `source_field = api`,
  from `GitHubClient.get_issue_hierarchy` in GraphQL batches of 25 (not from
  text);
- comments come from `GET /repos/{owner}/{repo}/issues/comments` (ETag on the
  first page; issue and PR conversation comments).

One source's references are replaced atomically on each read
(`GitStore.replace_references`), so reading twice stores the same rows and an
edited body/comment drops references it no longer contains. The primary key is
`(repo_id, source_number, source_field, source_id, ref_type, target_repo,
target_number, target_code)`.

The poll extracts title/body references for every item fetched by the issues
poll; it fetches hierarchy links (parent/sub-issues, API) only for issues
pending in `github_issue_hierarchy_sync` (no marker, or the marker's
`synced_updated_at` differs from the issue's `updated_at`), capped at 50 issues
per poll. `subIssues` is paginated in pages of 100 with `pageInfo`/`after`
until `hasNextPage` is false (an invalid or repeated cursor fails the batch),
so a parent with more than 100 sub-issues is read completely. The marker is
written only after the issue was processed successfully; a burst over the cap
— including issues cached before migration 10 — drains over the following
polls, even when the issues poll gets a `304`. `GitStore.list_issues_missing_hierarchy`
lists the pending issues (newest first). The full sync (`mool repo sync --all`)
extracts references for every fetched issue and comment and fetches the
hierarchy of every issue, marking them too. An issue GitHub does not return at
all in `get_issue_hierarchy` (deleted or converted to a PR) is marked
processed with reason `not_found` at its current `updated_at`, so it leaves
the pending list instead of consuming the 50-per-poll cap on every poll; a
failed batch (`None`) is still not marked. `github_issue_hierarchy_sync` stores
`repo_id`, `item_number`, `synced_updated_at`, `fetched_at` and `reason`;
`GitStore.get_issue_hierarchy_sync(repo_id, number)` reads it back.
`GitStore.get_references(repo_id, source_number=None)` reads the references
back.

## 3. Status history from GitHub timeline, GraphQL and board diffs

**Opt-in:** enabled with `[github] status_history = true` (default `false`). Off, no timeline or GraphQL status reads are made and no diff events are written; `mool repo backfill-issue-events` stays a manual command that never runs by itself.

`GET /repos/{owner}/{repo}/issues/{number}/timeline` is paginated
(`per_page=100`; the poll is bounded to 10 pages, the backfill reads every
page). Normalized events are stored in:

| Table | Columns | Notes |
|---|---|---|
| `github_issue_events` | `repo_id`, `item_number`, `event_id`, `event_type`, `field`, `old_value`, `new_value`, `actor`, `occurred_at`, `fetched_at`, **`project_id` TEXT NOT NULL DEFAULT ''**, **`source` TEXT NOT NULL DEFAULT 'timeline'**; PK `(repo_id, item_number, event_id)` | `item_number` is the issue or PR number. `event_type` is `closed`, `reopened` or `status_changed`. `field` is the Project field name (usually `Status`, or an option field from a poll diff) for status changes. `actor` is the GitHub login (`NULL` on a poll diff). `project_id` is the Projects v2 node id for status changes; `source` is `timeline`, `graphql` or `diff` (existing rows default to `timeline`). |
| `github_issue_event_sync` | `repo_id`, `item_number`, `event_count`, `fetched_at`, `status`, `gone_reason`, `gone_at`, **`status_fetched_at` TEXT**; PK `(repo_id, item_number)` | Marks that an element's timeline was read, even when it had zero events, so the backfill is resumable. `status` is `synced` (migration 10 defaults existing rows to it) or `gone` for elements GitHub answers with 404/410 **once the repo was confirmed readable**: `gone_reason = not_found`, `gone_at` is the time of marking, and they are not requested again and log once. A repo answering 403/404 to `GET /repos/{owner}/{repo}` is an access problem: nothing is marked `gone`, everything stays pending and one clear warning is logged per repo and run. `gone_reason = access` or no reason (rows marked before migration 11) is retried when the repo answers again: `GitStore.reset_issue_events_gone` makes them pending and `list_issue_events_gone(repo_id, retryable_only=True)` lists them. `status_fetched_at` records a successful GraphQL status-history read (migration 12); legacy sync rows keep it `NULL` so the status backfill picks them up. |

Event mapping:

| Timeline event | `event_type` | `old_value` → `new_value` |
|---|---|---|
| `closed` | `closed` | `open` → `closed` |
| `reopened` | `reopened` | `closed` → `open` |
| `project_v2_item_status_changed` | `status_changed` | previous status/column → new status/column (when GitHub sends them) |
| `moved_columns_in_project` | `status_changed` | `previous_column_name` → `column_name` |

Only those events are stored; other timeline events (labels, assignments, …)
are ignored. `event_id` is GitHub's event `id` when present, otherwise a
deterministic `h:<sha1>` of the event fields, and rows are inserted with
`INSERT OR IGNORE`: reading the same timeline twice never duplicates a row.
`occurred_at` follows the same local-naive ISO convention as the other
`github.db` timestamps (`_to_local_naive`).

Additional Projects v2 history paths (migration 12):

- **GraphQL `ProjectV2ItemStatusChangedEvent` (`source = "graphql"`)**: for
  every element whose timeline is read, `GitHubClient.get_issue_status_history`
  queries the issue **or** pull request `timelineItems` filtered to
  `PROJECT_V2_ITEM_STATUS_CHANGED_EVENT` (paginated, `max_pages` bounded on
  poll and unlimited on backfill), reading the Node id, `createdAt`,
  `actor { login }`, `previousStatus`, `status` and `project { id title }`.
  These events are exact (time and actor) for the `Status` field when GitHub
  records them (recent and older Status changes of issues and pull requests
  come back from the real API; the REST issue timeline does not return them).
  A failed GraphQL read (`None`) does not discard `closed`/`reopened`: it is logged and
  `status_fetched_at` stays `NULL` so the next backfill retries the element.
  When both paths report the same Status transition (same field, values and
  second), the GraphQL event is kept and the REST one is dropped.
- **Poll diff of board option fields (`source = "diff"`)**: every
  `upsert_project_items` compares the stored `single_select` and `iteration`
  values of each card with the new read before replacing them and emits a
  `status_changed` event per changed value (`old_value`, `new_value`,
  `project_id`, `actor = NULL`, deterministic `diff:<sha1>` id). `occurred_at`
  is the **poll time** (an upper bound on when the change happened) and the
  first read of a card emits nothing. Only the project's home copy (lowest
  linked `repo_id`) emits them; they are attributed to the card's
  `content_repo` when that repo is registered (otherwise skipped, never
  misattributed to the board's repo). A matching stored event within one hour
  (another copy or a timeline/GraphQL event) is not duplicated, and a timeline
  or GraphQL status event replaces a matching diff event. This path captures
  option-field changes GitHub does not emit as timeline events (other
  single-select/iteration fields, or any Status change missing from the
  timeline), at poll-time precision and without an actor.

The issues poll reads the timeline and GraphQL status history of new or
updated elements (capped at 20 per poll). It also reads, first, any pending
element with **Projects movement** captured as a poll diff
(`list_project_moved_missing_events`) — even on a `304`, because moving a card
in Projects does not change the issue's `updated_at` — so a column change in
the report window gets its exact GraphQL history instead of only a poll-time
diff (or nothing). Older cached elements are filled with:

```bash
mool repo backfill-issue-events [PATH | --all-registered] \
    [--missing | --all] [--limit N] [--pause SECONDS]
```

`--missing` (the default) asks elements with no sync marker **or** with a
`synced` marker whose migration-12 `status_fetched_at` is `NULL`, with elements
that have a Projects diff event first and then newest first. `--all` re-reads
every cached element (except `gone`), least recently read first, so reruns
rotate over the whole cache. `--limit` caps elements per run across repos
(default 100) and `--pause` sleeps between elements to pace the API calls. It
is resumable and exits non-zero when any element or repo access check fails.
Before marking elements `gone` it checks the repo once per run
(`GET /repos/{owner}/{repo}`): a 403/404 leaves everything pending, is reported
once for that repo and does not make the run fail (exit 0 when nothing else
failed); any other failed repo check (e.g. 500) is reported as a failed repo
and exits 1. A 404/410 on an element of a readable repo marks it `gone` with
reason `not_found`: it is not asked again and does not fail the run; 403/429
are treated as transient (not marked) and stay pending for a later retry. When
the repo answers again, retryable `gone` rows (`access`, or a legacy row
without a reason) are reset and read again. `GitStore.get_issue_events` reads
the history and `list_issues_missing_events` lists the pending ones (Projects
movement first).

**Scope of the history.** Only elements whose history was read carry
`status_fetched_at`; the rest keep whatever REST timeline/poll-diff events
were observed (new/updated elements and moved cards are read by the normal
poll, the full backlog is filled with the backfill above). `activity.v1`
documents this per event in `source` and exports a stable cross-source
`event_key` alongside `event_id`: REST `closed`/`reopened` events keep GitHub's
numeric REST event id in `event_id` while GraphQL `status_changed` events keep
the GraphQL node id (`PVTE_…`); `event_key` is `k:<sha1>` over the canonical
fields so two sources match the same event without changing `event_id`.

## 4. GitHub tokens per owner (E20 change 4)

```toml
# ~/.moolmesh/config.toml
[github.tokens]
acme = "file:/run/secrets/acme"      # read from a file
globex = "env:GLOBEX_GITHUB_TOKEN"   # read from an environment variable
```

`[github.tokens]` maps a GitHub owner (organization **or** user, compared
case-insensitively) to its token. Each value is `file:PATH` (the file content,
stripped), `env:VAR` (the variable value) or a literal. The client chooses the
token by the repo owner for every REST path and GraphQL variable
(`/repos/<owner>/...`, `/orgs/<owner>/...`, `/users/<owner>/...`, `owner` /
`login` variables, and Projects v2 ids remembered from their repo).
**Fallback:** an owner without an entry — or whose entry is empty/unreadable —
uses the single global token exactly as before (`[github] token`,
`GITHUB_TOKEN_FILE`/`GITHUB_TOKEN`, `gh auth token`). No configuration is
rewritten. Values are never logged or printed; an unreadable entry logs only
the owner's name. `mool doctor` prints `GitHub tokens by owner: acme, globex`
(names only, only for owners that resolve) next to the global token line.

## 5. Commits of clone-less repos (E20 change 6)

```toml
[github]
remote_commits = true
```

Opt-in, **off by default**. When enabled, the GitHub harvester reads the
commits of the **default branch** for repos of kind `remote` (followed through
the API, no local clone) with `GET /repos/{owner}/{repo}/commits` (paginated,
100 per page, ETag on the first page; the default branch name is read once
with `GET /repos/{owner}/{repo}`). The token needs the **Contents: read**
permission; without it GitHub answers 403/404 and the sync simply leaves
those repos without API commits.

The commits are stored in the existing `git_commits` table (no new migration):
sha, author name/email, normalized local-naive timestamp, subject, merge flag,
default branch name, issue refs and Co-Authored-By detection, same fields as a
local clone. `UNIQUE(repo_id, sha)` + `INSERT OR IGNORE` makes repeated polls
idempotent. Cloned repos (`kind` `code`, or any repo with a local clone) are
never fetched through the API, so their commits are not duplicated; the poll
runs in the milestone loop (every 60 s) behind the flag.

## 6. Local read-only MCP tools and GitHub-only production (E20 change 9)

The new coordination data is exposed through **stdio-only, read-only local MCP
tools** (no network transport; that is a separate change) in `hub/mcp_server.py`:

| Tool | Reads | Filters / shape |
|---|---|---|
| `get_github_projects` | `github_projects`, `github_project_items`, `github_project_item_fields` | `repo`, `project_id`, `owner`, `number`; cards with typed `fields` (`single_select`, `iteration`, `date`, `number`, `text`) and `content_repo`; cards paginated (`limit` 1–500, `offset`), with `total`, `total_projects`, `returned`, `has_more`, `next_offset` |
| `get_github_references` | `github_references` | source `repo`, destination `target_repo` / `target_number` / `target_code`, plus `ref_type`, `source_number`, `source_field`; paginated the same way |
| `get_github_issue_events` | `github_issue_events` | `repo`, `issue_number`, local-day range `since`/`until` (YYYY-MM-DD in `[user] timezone`), `event_type`; oldest first within each repo/issue, `occurred_at` as UTC `…Z`, plus `project_id` and `source`; paginated |
| `get_activity` | the `activity.v1` document | the same filters as `mool activity export` (`since`, `until`, `repo` list, `allow_incomplete`, `reference_sources`), returning the same payload |

All four return a dict and carry `stale_server` / `freshness` like the existing
GitHub MCP tools. Under `hide_project_names`, visible repo/org/board labels (and
close targets in `activity.v1`) are masked with `masked_label`; no per-person
breakdown is added (`[team] per_contributor` continues to govern
`get_portfolio_production`). `mool activity export` applies the same label
masking when `hide_project_names` is active; the flag masks labels, not free
text (issue/card titles, `text` field values) or person fields (`author`,
`assignees`, `actor`), which are exported as stored, like the existing MCP
tools. A missing or unmigrated `github.db`, an unknown or
excluded repo, invalid dates and an uncovered period return an empty result with
a `reason` (and `note` in `activity.v1`) instead of raising. Excluded repos are
never surfaced.

The **production view** (`get_portfolio_production` MCP and
`/api/workspace/portfolio/production`) now includes every followed repo with
cached GitHub issues/PRs, even without local agent sessions (including
`github_only` containers where `workspace.db` has no sessions or does not
exist). Such rows have `sessions: 0`, real all-time and window outcome, and the
explicit mark `sessions_measurable: false` / `sessions_basis:
"no_local_sessions"`. Rows for projects with local sessions keep their exact
previous shape.

**Privacy guard.** With `hide_project_names` active no new GitHub-only row is
added: the view returns exactly the rows 1.39.1 already showed — remote-only
repos with GitHub activity in the window, labels masked, with the legacy shape
(no `sessions_measurable`/`sessions_basis`) — and omits the change-9 rows.

## 7. REST quota budget and no-harvest mode

Every recurring REST request from the daemon goes to
`/repos/{owner}/{repo}/...`; the `orgs/*` (or `users/*`) listing is called
only by `mool repo add --owner` (`GitHubClient.list_owner_repos`, one-off,
paginated 100/page), never by a daemon. `/rate_limit` does not spend quota;
GraphQL (PR stats, hierarchy, status history, Projects v2) uses its own
5,000-points/hour bucket.

For the measured scenario (53 repos, 5 owners), before this fix (v1.39.0 and
the branch tip before it):

| Request | Cadence per repo | ETag | Charged before | Charged after |
|---|---|---|---|---|
| `GET /repos/{o}/{r}/milestones` | 60 s (53/min) | no → yes | 3,180/h | ~0 (304; 200 only when a milestone changes) |
| `GET /repos/{o}/{r}/issues`, page 1 | 15 s → 60 s | yes | 12,720 conditional/h at 15 s; 304 free, 200 only changed | 3,180 conditional/h at 60 s; charged only when changed |
| `/issues`, pages 2..N | on a changed poll | no | up to 57 extra pages per change wave (13 repos with >100 items) | 0 in normal waves: stops when a page reaches items older than the previous top |
| `/issues/comments` | only on a changed issues poll | page 1 yes; pages 2..N stop at the known top | 304 free on page 1; every changed poll re-read all pages of a repo with >100 comments | page 1 304 free; pages 2..N stop at the previous top like issues (0 in normal waves) |
| `/issues/{n}/timeline` | per new/updated element (≤20/poll) | no | 1+ charged calls per updated element | same; fewer duplicate updates with 60 s polls |
| `GET /repos/{o}/{r}` (identity) | 6 h | yes | ~9/h, 304 free | same |
| `GET /repos/{o}/{r}/commits` (opt-in) | 60 s, remote repos only | yes | 0 by default (304 free) | same |
| `GET /orgs/{owner}/repos` | `mool repo add --owner` | no | 0 recurring | same |

The measured ~70 REST/min (~4,200/h) of the shared token decompose as 53/min
(3,180/h) of unconditional milestone polls per 53-repo daemon. The remaining
~17/min matches a separate local ingester sharing the token on the measured
machine (16.7/min), plus the changed issues pages/comments/timelines. The
issues ETag really returns 304: 53 × 4 = 212
polls/min would be visible otherwise. After the fix a daemon's deterministic
charged baseline is 0/h (milestones and identity are conditional and `/orgs`
is absent); only changes spend, and the 60 s cadence plus the pagination stop
keeps that well under the 1,000 REST/h target. The conditional 304 requests
(about 6,360/h for issues + milestones at 60 s) cost no quota.

The ETags (`_etags`, keyed `owner/repo/{issues,comments,milestones}`) and the
known-top maps live in memory in the harvester: they do not survive a daemon
restart. The first poll after a restart is a charged `200` per repo (issues
page 1 plus up to 10 pages per repo, milestones, identity, comments), a one-off
of a few hundred requests in the measured 53-repo copy (110 issue pages), not
an hourly cost; the next polls are `304` again.
Other REST endpoints without an ETag: `GET /issues/{n}/timeline` (per
new/updated element, 1+ pages, at most 20 elements/poll/repo), pages 2..N of
issues/comments when more than 100 elements changed in one window (the
known-top stop does not trigger), the `GET /repos/{o}/{r}` accessibility check
after a 404/410 timeline, and pages 2..N of opt-in remote commits. PR stats,
hierarchy, status history and Projects v2 are GraphQL (separate 5,000
points/hour bucket); owner tokens only choose the token per owner and add no
requests.

```toml
[github]
issues_interval_seconds = 60        # default 60 (was 15)
milestones_interval_seconds = 60    # default 60
min_remaining = 0                   # 0 = never pause (default)
[daemon]
no_harvest = false                  # true = serve stored screens/API only
```

- `[github] min_remaining` (`GitHubClient(min_remaining=...)`): when a REST
  response reports `x-ratelimit-remaining` below the floor, the next REST call
  sleeps until `x-ratelimit-reset` (+1 s), once per window, with a log line
  that never includes the token. GraphQL is a separate quota and is not
  REST-paced. `0` is today's behavior.
- `--no-harvest` on `mool dashboard`, `mool daemon start` and `mool daemon
  restart`, or `MOOLMESH_NO_HARVEST=1` (wins over `[daemon] no_harvest`): no
  provider watchers, Git/GitHub harvesters, workspace observer/attributor or
  tmux collection; the HTTP server still serves every screen and API from the
  existing databases. `/health` stays `healthy`, lists `watchers: {}` and
  reports `"mode": "no-harvest"` (`"mode": "harvest"` otherwise). A test or
  preview daemon on another port can share the data without spending any
  GitHub quota.

## Compatibility

- Coordination options that spend extra quota or disk are **off by default**
  (`[github] board_fields`, `status_history`, `references`; `remote_commits`
  too). With the defaults the daemon keeps the 1.39.1 Projects lite read and
  asks GitHub for the same or fewer requests than 1.39.1; enabling any option
  is an explicit user action.
- With `hide_project_names` active, the production view adds no change-9
  GitHub-only rows: it returns the same rows as 1.39.1 (remote-only repos with
  activity in the window, labels masked, same shape); a read of an empty
  `workspace.db` does not create its schema.
- `mool snapshot export` / `snapshot.v1` is unchanged: same schema version
  (`1.0`), same fields, same bytes for the same data. The new tables and the
  migration 10/11/12/13 columns are not read by it, and no existing column
  changes.
- `activity.v1` is `1.1`: additive optional fields (`board[].content_repo`,
  `events[].project_id`/`project`/`source`/`event_key`,
  `freshness.boards`), cards unique document-wide by `(project_id, item_id)`
  with all cards of exported boards (not filtered by `content_number`),
  nullable `content_number` for drafts, and the optional `--reference-sources`
  filter (`get_activity` accepts the same list). The `1.0` fields keep their
  names and shapes; `snapshot.v1` stays `1.0` and byte-identical.
- Migration 12 and 13 are additive; a `github.db` at migrations 9-11 still
  exports (new fields empty/`timeline`) without being migrated.
- Dashboard endpoints and MCP tools keep their existing shapes; the new MCP tools and the `sessions_measurable`/`sessions_basis` fields on GitHub-only production rows are additive.
- `mool-ops` is unaffected (it only consumes the snapshot and effort exports).
- The new tables cascade on `repos` removal (`mool repo remove`), like the
  existing repo data.
