# MoolMesh Roadmap

Last updated: December 2026 — v1.44.0

---

## Delivered

### v1.0–v1.4 — Foundation

- 4 providers: Claude Code, Codex (GPT-5), Qwen CLI, OpenCode
- Live dashboard with SSE streaming, analytics, Project Pulse, Code Timeline
- MCP server (read-only, stdio) with 6 query tools
- Agent-friendly CLI (`mool query`) for agents without MCP
- Daemon mode, systemd compatibility, auto port fallback
- Digest engine: L1 stats → L2 template → L3 LLM narrative
- Git/GitHub integration: commits, PRs, issues, milestones, Projects v2
- PyPI package (`pip install moolmesh`)

### v1.5 — Session Intelligence

- Session metadata table with titles, models, git branches, costs
- Full text storage in separate `event_content` table
- Session export (`mool export`) — markdown and JSON transcripts
- Full-text search across complete session content
- Git branch correlation — link sessions to branches
- `mool sessions` CLI with filters by provider, branch, time window

### v1.6 — Cross-Session Linking

- Explicit linking via `mool link` between any two sessions
- Temporal detection via `mool detect-links` — finds sessions sharing files within a time window
- `mool chain` / `mool query chain` — view session chains across providers
- `get_session_chain` MCP tool — agents can query related sessions
- `get_session_detail` enriched with `linked_sessions` automatically
- Phase 3 (semantic similarity via LLM) remains planned for a future version

### v1.7 — Cursor, Windows & universal MCP setup

- **Cursor provider (5th)** — auto-discovers and ingests Cursor agent/composer conversations from `state.vscdb` (`cursorDiskKV`) by `rowid`, attributed to projects via workspace mapping. `Provider.CURSOR` + full quartet.
- **`mool mcp setup <client>`** — universal MCP client configuration (Cursor, Codex, Qwen, OpenCode) in each client's native format.
- Windows path handling, daemon graceful degradation, PID/encoding fixes.

### v1.8 — Windows daemon, GitHub hardening & MCP pagination

- **Windows daemon support** — `mool daemon start` on all platforms; `uv tool install moolmesh` as recommended Windows installer.
- **GitHub client resilience** — retry/backoff, `Link`-header pagination for issues, robust handling of truncated / `IncompleteRead` responses.
- **MCP pagination & ordering** — `offset` and `order` on `get_session_events` / `get_recent_events` / `search_events`.
- Codex watcher crash-resilience (None fields, list payloads, ghost `[user input]` events).

### v1.9 — Observe-base hygiene

Hardened session-lifecycle fidelity before climbing further (VISION §4):

- **#16** — honest session lifecycle: `is_active` now means "no end observed", flipped to `0` only on a terminal signal observed in the session file (Claude `/exit`), never inferred from recency; `first_event_at` backfills instead of freezing empty. New additive `ended_at` / `ended_reason` columns record why/when a session ended.
- **#17** — `tool_result` classified distinctly from a user message: Claude tool outputs riding inside `role="user"` entries no longer count as human input (prerequisite for the Workspace resolver).
- **#18** — timestamp honesty on resumed sessions: ingest-based `last_activity_at` (`MAX(events.created_at)`) and per-event `created_at`, distinct from the original message time.

### v1.10 — Workspace axis Phase A

First step of the Workspace axis (VISION §6): recover project-first, multi-project attribution over data MoolMesh already persists.

- **#20** — `path → workspace` resolver: maps each absolute `events.file_path` to the project that owns the file (M:N), via an identity ladder `git-remote → git-root → path-hash` that survives rename/move/clone and exists even without git (`.git/config` parsed by hand — no `git` subprocess). Attribution lives in a **separate `workspace.db`**; `backfill_from_events` reads `events.db` read-only and skips non-absolute rows (Bash command strings). New `mool workspace {backfill,list,session,sessions}` CLI and 3 read-only MCP tools (`get_session_workspaces` / `get_workspace_sessions` / `list_workspaces`, `[]` when the DB is absent). Additive: the existing `project` field, the MCP contract, `events.project`, and `linker.py` are untouched. This is the *recovery half* — correct attribution of agent work — not the full portfolio (that lands with the Phase B watcher).

### v1.11 — Workspace axis Phase B

Second step of the Workspace axis (VISION §6): observe the **work**, not just the sessions — a folder becomes visible even with zero agent/git activity.

- **#21** — filesystem watcher: a pure-stdlib, standalone watcher (never touches `EventStore` / the SSE hot path) that observes **opt-in marked roots** — bounded recursive scan + a **per-root mtime cursor** (no watch-per-file, so no FD ceiling; cursor anchored to `scan_start − 1s` so mid-scan writes are never dropped). **Containment = correctness:** built-in default excludes (VCS internals, dependency dirs, build outputs, OS/cloud sync + caches) pruned in-place, plus per-root excludes and a `max_depth` bound; symlinks not followed. Emits `path-touch` rows resolved to workspaces via the Phase A resolver (#20), into additive `path_touches` / `fs_cursors` tables in the **separate `workspace.db`** (`CREATE TABLE IF NOT EXISTS` — no migration; **zero new writes to `events.db`**). New `mool workspace root {add,list,remove}` + `mool workspace touches` CLI, MCP `get_workspace_touches` (and a filesystem-`touches` count on `list_workspaces` / `get_session_workspaces`), and a `hide_project_names` privacy flag. Additive: the existing `project` field, the MCP contract, `linker.py`, and the #20 resolver are untouched (Phase B *consumes* the resolver).

### v1.12 — Workspace axis Phase C

Final step of the Workspace axis (VISION §6): roll the attributed path-touches into a **machine-wide portfolio** and add a **local delivery signal** — the axis is now complete (A + B + C); only the deferred cross-machine Phase D (v2.x) remains.

- **#22** — portfolio rollup + `delivery_candidate`:
  - **Signal-agnostic portfolio rollup** — a materialized projection (`workspace_rollup` in the separate `workspace.db`, keyed `(workspace, day)`, additive `CREATE TABLE IF NOT EXISTS`) where a node lights up whether the activity came from a **session**, the **filesystem**, or **git** — a real UNION over three differently-shaped sources (git resolved via the Phase A ladder so a repo root and a deep path collide on one node), folded in at build time so the read stays single-table. Keyed `INSERT OR REPLACE` (never wipe-and-rebuild — the rollup is the only durable per-day filesystem record); per-signal counts kept separate (incommensurable units), each node reports which `sources` lit it.
  - **`delivery_candidate`** — a **local, structural** guess of likely delivery, surfaced as a **candidate with confidence, never a bare "done"**. Quiescence is a **precondition only**, measured against the **real clocks** (`path_touches.last_seen`, git commit times, session `ended_at`/`last_event_at` from #16 — read-only, never the backfill-pinned `path_attributions.first_seen`); a row is written only when a **second co-occurring signal closed the burst** and that signal is **recorded per row** (auditable): `session_close`, `git_commit`, or `root_artifact`. **No LLM.** Three clock formats normalized to aware UTC before any comparison.
  - **Dashboard** — the axis's first frontend surface: a **read-on-load** portfolio view (`/portfolio` + `/api/workspace/{portfolio,delivery}`) over `workspace.db`; the **SSE schema is untouched** (no API-version bump), hot path unaffected. New `mool workspace {rollup,portfolio,delivery}` CLI and MCP `get_portfolio` / `get_workspace_activity` / `get_delivery_candidates` (all masked by `hide_project_names`). Additive: the `project` field, the MCP session contract, `linker.py`, and `events.db` are untouched.
  - **Known limitation** — the rollup's per-day bucketing keeps git days in local time vs. session/filesystem in UTC (±1-day edge near local midnight); quiescence is unaffected. Follow-up in [#23](https://github.com/fmicalizzi/moolmesh/issues/23).

### v1.13 — Portfolio intelligence (Stage 1: grouping)

First stage of the portfolio-intelligence epic ([#24](https://github.com/fmicalizzi/moolmesh/issues/24)): the `/portfolio` view now identifies real **projects** instead of listing ~376 flat folders (on a real machine ~49% are agent-harness folders).

- **#24 (Stage 1)** — collapse harness noise + hierarchical grouping. A new **read-layer classifier** (`hub/cache/portfolio_classifier.py`) maps every workspace into a 4-category taxonomy, materialized into an additive, **fully-rebuildable** `workspace_classification` table (contrast the durable `workspace_rollup`):
  - **A. Harness → collapse** onto the real project — primary via the session `cwd` embedded through the scratchpad's session uuid (`events.db`, read-only, no decode); fallbacks are exact encode-match against known real dirs then a filesystem-validated decode (the naive `replace('-','/')` is lossy — Claude encodes `/`, `_` and `-` all to `-` — so `widget-services` is never split into `widget/services`).
  - **B. deep subdirs** + **C. materials/reports/exports** nest under their nearest real ancestor; **D. config dotfolders** de-prioritized (D1 nested) or orphaned (D2 home-level dotfolders + degenerate/system roots → a collapsed "sin clasificar" section).
  - **Surface** — new `get_portfolio_grouped` MCP tool + store method (harness activity folded **at read time**; the rollup is never re-keyed), a `collapsed_harness` count per project (nothing deleted — grouped), `hide_project_names` masking recurses into labels + children. Hierarchical **read-on-load** `/portfolio` (SSE untouched). New `mool workspace classify` / `portfolio --grouped`.
  - **Additive** — resolver (#20), watcher (#21), `events.db`, the `project` field, `delivery_candidate` and SSE are untouched. **No charts (Stage 2) or client attribution (Stage 3)** — those stay in epic #24.

### v1.14 — Portfolio intelligence (Stage 2: production-over-time)

Second stage of the portfolio-intelligence epic ([#24](https://github.com/fmicalizzi/moolmesh/issues/24)): the `/portfolio` view now leads with an **honest production chart** over the Stage-1 grouping.

- **#24 (Stage 2)** — production-over-time. One **contribution strip per canonical project** (a cell per day of the window, shaded by session count that day), built on a deliberately honest metric:
  - **Effort, not duration** — each session is a unit of work (session count + active days); duration is never used (resumed sessions span months; formats differ across providers).
  - **Ingestion dating** — sessions dated by `MAX(events.created_at)`, bucketed to the local day (honest on resumed sessions, #18; timezone-consistent with #23). `first/last_event_at` are not used.
  - **Canonical aggregation** — rolled up over `workspace_classification.project_key` (Stage 1), so harness/scratchpad folds into its real project. **Multi-provider**: colored by the day's dominant agent, ordered by recency. **Window toggle** 4d / week / month (read-on-load).
  - **Deliverables** = image/video count from `path_touches` (the watcher) — 0 until a root is marked, surfaced honestly, never a silent zero.
  - **Surface** — new `get_portfolio_production(days)` MCP tool + `/api/workspace/portfolio/production` route; charts are hand-rolled **inline SVG** (zero-dep); `hide_project_names` masks labels. Also **fixes** the Stage-1 leaf-project caret (no expand affordance on projects without children).
  - **Additive** — resolver (#20), watcher (#21), `events.db`, the `project` field, `delivery_candidate`, SSE and the Stage-1 classification are untouched (consumed only). **No client attribution (Stage 3)** — that stays in epic #24; a "cold projects" view is a known follow-up (**#25**).

---

### v1.15 — Project Intelligence (Unit 1: outcome layer)

First unit of the **Project Intelligence** epic ([#26](https://github.com/fmicalizzi/moolmesh/issues/26)): the portfolio moves from measuring *effort* to also surfacing *outcome* (the "Correlate" rung — activity ↔ delivery).

- **#27 (Unit 1) — outcome layer.** The production view now carries, next to the effort columns, the **authoritative delivery already ingested in `github.db`**: **merged PRs + closed issues + open issues** per **canonical project** (`workspace_classification.project_key`, so harness folds into its real project). e.g. *shop: 39 ses · 10d · 180 PR · 101 cerr · 52 abiertos*.
  - **Fact, not heuristic** — a merged PR / closed issue is a **fact** for git-backed projects, a distinct signal from `delivery_candidate` (#22, the gitless heuristic); the two are never conflated.
  - **Contributor-agnostic (team latent)** — all authors summed at project level; no per-person breakdown, `author` never surfaced. All-time totals, labelled as such in the UI (not window-scoped like effort).
  - **`github.db` read-only** — the join goes one direction (portfolio reads `github.db`, `mode=ro`); nothing writes back.
- **#27 (Unit 1) — explicit folder-monitoring opt-in.** A `[workspace] filesystem_monitoring` flag (default on) makes the Phase B watcher an explicit, discoverable toggle; it gates **only** folder monitoring — agents, GitHub and the portfolio (incl. the outcome layer) stay on regardless. Dashboard shows the state + how to enable.
- **Additive** — `delivery_candidate` (#22), resolver (#20), watcher (#21) logic, `events.db`, the `project` field, SSE and the Stage-1 classification are untouched (consumed only). Zero new dependencies.

### v1.16 — Project Intelligence (Unit 2: derived project state)

Second unit of the **Project Intelligence** epic ([#26](https://github.com/fmicalizzi/moolmesh/issues/26)): the portfolio stops showing effort and outcome as two separate figures and **fuses them into one honest per-project state** — the integrator of the epic.

- **#28 (Unit 2) — derived project state.** Every canonical project now carries a single **state** chip (in both the production strip and the grouped list), fusing **local activity** (session ingest / filesystem / git) with the **GitHub outcome** layer (#27): **🟢 activo · 🟡 enfriándose · 🔵 entregado · 🟠 estancado · ⚪ pausado**. Recent activity → *activo*; tapering → *enfriándose*; a quiet project is split by outcome — a merged-PR/closed-issue that closed the burst → *entregado* (a git **fact**; gitless falls back to `delivery_candidate`, never conflated), open issues still hanging → *estancado*, quiet-with-nothing-open → *pausado*.
  - **Honest clocks only** — quiescence age from the *real* last activity (session ingest `created_at`, `path_touches.last_seen`, `git_commits.timestamp`, all aware-UTC via `_parse_ts`); never the backfill `first_seen`, never session `duration`. No real activity → **no state** (evidence-first).
  - **`outcome_measurable` (has-repo vs not)** — from the *repos* side of `github.db`, so a repo with **0 PRs is still measurable** (can be *estancado*), while a **gitless** project is *not measurable* and never reads *estancado* for lacking PRs it could never have.
  - **A read of evidence, surfaced with its basis** — each state carries the signal that determined it + its last-activity age, the same discipline as `delivery_candidate`; never a bare flag.
- **Absorbs the cold-projects view (#25)** — the quiet states (*pausado/enfriándose/estancado*) are the cold surface, each with its last-activity age; #25 folds in and closes.
- **Additive** — `delivery_candidate` detection (#22), resolver (#20), watcher (#21), the `project` field, and SSE are untouched; `events.db`/`github.db` read **read-only**; `author` never surfaced (team latent). Zero new dependencies.

### v1.17 — Project Intelligence (Unit 3: client/org hierarchy)

Third and final unit of the **Project Intelligence** epic ([#26](https://github.com/fmicalizzi/moolmesh/issues/26)): the portfolio grows a third tier — **client/org → project → materials** — so the work reads by *who it's for*. **Closes epic #26.**

- **#29 (Unit 3) — unified client/org hierarchy.** A read-layer projection hangs a client tier over the Stage-1 grouping via a **client attribution ladder**: manual override → **git-remote owner** (primary) → **parent-folder convention** (gitless fallback). Orgs are matched **case/underscore-insensitively** (`_acme` / `Acme` → `acme`), so the non-git materials folder **reconciles onto the same client** as its git products — filesystem + GitHub org as two feeds of one tree.
- **Client classification.** A known client org (`[workspace] client_orgs`, curatable, **auto-seeded** from github.db repo owners ∪ workspace.db orgs with ≥2 projects) → a **client node**; the owner's own org (`personal_orgs`) → projects shown **loose**; an unknown git org → **externos/referencia** drawer; a shared workspace of the owner's own (`SHARED-WORKSPACE`) → its own **top-level node**, never forced under a client.
- **Client rollup (contributor-agnostic).** Effort (`active_days` **UNIONed**, not summed), **outcome** (merged-PR/closed-issue, all authors summed), and the **hottest** project state all roll up to the client, each with its evidence.
- **Starts invisible** — no owner identity → **flat no-op** (byte-for-byte pre-#29); one config line (`personal_orgs` / `github_handle`) activates it.
- **Consumes, doesn't change** — `delivery_candidate` (#22), the outcome layer (#27) and derived state (#28); resolver (#20), watcher (#21), the `project` field, SSE and `events.db`/`github.db` (read-only) untouched; `author` never surfaced. Zero new dependencies.
- **Follow-up [#30](https://github.com/fmicalizzi/moolmesh/issues/30)** — container split (`SHARED-WORKSPACE` → its distinct child projects/clients) needs re-anchoring at the resolver and is deferred.

### v1.18 — Portfolio UX redesign (layout)

Part A of the `/portfolio` UX pass ([#35](https://github.com/fmicalizzi/moolmesh/issues/35)) — **presentation only**, reclaiming the wasted horizontal space and making the view scannable.

- **Production strip fills its column.** The inline SVG (`preserveAspectRatio="xMinYMid meet"`, rendered left-anchored at its ~65px natural width, leaving a ~1200px void) is replaced by a flex row of equal-flex cells that span the full width — same semantics (color = dominant provider, opacity = session volume), still hand-rolled and zero-dep.
- **Dense, aligned rows** (~2–3× more projects per screen): single-line names, `github.com/` dropped, 1-line + ellipsis + tooltip; column headers on a shared grid; **derived state as a leading color-dot scan-anchor** column.
- **Outcome as a first-class column** with an honest tri-state — merged-PR / closed / open counts (merged PRs weighted), a real `0 entregado`, and `— sin repo` for the not-measurable case (no longer conflated as one grey "— entreg.").
- **Consumes, doesn't change** — resolver/state/outcome (#27/#28/#29), SSE (read-on-load) and `hide_project_names` masking untouched; zero new dependencies. Follow-up **[#36](https://github.com/fmicalizzi/moolmesh/issues/36)** (data-accuracy audit) remains open.

### v1.19 — Portfolio UX redesign (charts + KPIs)

Part B of the `/portfolio` UX pass ([#37](https://github.com/fmicalizzi/moolmesh/issues/37)) — the "new space" on top of the clean Part-A layout, **presentation only**, still zero-dep (inline hand-rolled SVG/`<div>`, no chart library).

- **KPI tile row** — proyectos activos, PR mergeados (labeled all-time, since outcome counts are all-time totals), entregados, estancados, clientes activos; number + label + a status-colored accent (no series color).
- **State distribution + recency histogram in one card** — a stacked bar with an icon+label+count legend (status palette, never color-alone), and projects bucketed by last-activity age (`state.age_days`, real clocks, not window-bounded: hoy / 1–3d / 4–7d / 8–30d / >30d, with a `sin dato` bucket).
- **Top by activity / by delivery** — horizontal bars, one hue per measure + direct labels; the delivery chart keeps the tri-state honesty (hatched `sin repo` track, real-0 ≠ not-measurable) via the same `isMeasurable()` predicate as the Part-A column.
- **Palette discipline** — the provider trio fails as a color-only identity channel (cyan↔purple ΔE 14.2, validated), so nothing distinguishes series by color alone.
- **Consumes, doesn't change** — resolver/state/outcome (#27/#28/#29), SSE (read-on-load) and masking untouched; zero new dependencies. Follow-up **#36** (data-accuracy audit) remains open.

### v1.20 — Live portfolio (scheduled attribution)

The daemon keeps the portfolio current ([#39](https://github.com/fmicalizzi/moolmesh/issues/39)): no more manual `mool workspace backfill` to see new sessions and projects.

- **Incremental session→workspace attribution** on the daemon cycle (every 5 min), driven by an `events.id` cursor in `workspace.db`. `MAX(id)` is read first and the cursor advances only after the commits succeed, so no rows are lost (the #34 lesson). `events.db` is still read `mode=ro`.
- **Derived tables refreshed** (rollup → delivery candidates → classification) on new attributions or at least hourly, so fs/git-only activity also stays fresh.
- **Toggle** `[workspace] auto_attribution` (default on), independent of `filesystem_monitoring`. **Freshness exposed** (`last_attribution_at` / `last_attribution_error`) in the monitoring API, so staleness is visible instead of silent.
- **Hardening:** disk I/O moved outside the store lock and transactions (cloud-offloaded folders); classification and candidates written atomically for concurrent dashboard reads.

### v1.21 — Codex in the portfolio + event-time dating

Codex work becomes visible ([#40](https://github.com/fmicalizzi/moolmesh/issues/40)) and session activity is dated by when it happened ([#42](https://github.com/fmicalizzi/moolmesh/issues/42)). Shipped together so history is re-derived once, correctly.

- **Codex parser** reads the current `custom_tool_call` format (`exec` JS / `apply_patch`). Touched files are extracted by regex (no JS eval), resolved against `workdir`, and stored untruncated. The per-file session context is fixed.
- **cwd fallback** for any provider: sessions with no file path are attributed to their working directory (`via='cwd'`), and those edges are replaced once a real file edge appears.
- **Event-time dating:** `path_attributions.event_ts` (earliest event, mixed formats parsed to UTC). The rollup buckets sessions by that UTC day. A one-time migration resets the cursor so the daemon re-derives the history automatically, and the one-day backfill spike spreads back over the real days.
- **Rollup reconcile:** session counts are recomputed from edges (fs/git history untouched), removing an old double count.

### v1.22 — Portfolio freshness + test isolation

- **Freshness indicator** in `/portfolio` ([#43](https://github.com/fmicalizzi/moolmesh/issues/43)): "actualizado hace X", with warnings for a stale portfolio (> 2× the attribution interval), a failed cycle (error type only), auto-attribution off, or a config change not yet applied. It re-fetches only the monitoring endpoint every 60 s and never relies on color alone.
- **Test isolation** ([#44](https://github.com/fmicalizzi/moolmesh/issues/44)): the suite runs against a throwaway home set before any import, and a guard aborts if a path escapes it. Real-data tests are opt-in and read-only. The folder watcher is stopped cleanly on shutdown.

### v1.23 — Full history ingestion

Everything you did before installing MoolMesh, or while the daemon was down, becomes visible ([#45](https://github.com/fmicalizzi/moolmesh/issues/45)).

- **`mool backfill`** imports all Claude / Codex / Qwen history outside the live window. It's resumable, idempotent, batched, has `--dry-run` / `--since` / `--provider`, and is safe alongside the daemon.
- **Daemon catch-up** after downtime (bounded, no SSE flood), tracked in a new `watcher_state` table.
- **`--reparse codex`** re-ingests pre-v1.21 Codex sessions with the current parser. It needs `--yes`, backs up first and runs one transaction per session.
- **Cloud-only placeholders** (iCloud/FileProvider `SF_DATALESS`, Windows recall attributes, `.icloud`) are detected and skipped without triggering a download.
- **History stays out of "recent":** an `events.historical` flag with a partial index keeps the live feed, startup stats and SSE replay live-only. v1.23.1 ([#53](https://github.com/fmicalizzi/moolmesh/issues/53)) also dates imported history by event time in project state and the production view, not by import time. v1.23.2 fixes offsets shared by files with the same first KB ([#50](https://github.com/fmicalizzi/moolmesh/issues/50), lost events recovered by `mool backfill`) and opens provider databases strictly read-only ([#51](https://github.com/fmicalizzi/moolmesh/issues/51)).
- **v1.23.3** ([#55](https://github.com/fmicalizzi/moolmesh/issues/55)): honest daemon exit codes (exit 1 when it cannot start, no silent port moves, PID handshake on background start/restart), `Restart=always` guidance for systemd, `--foreground`, and `mool daemon status` no longer kills the daemon on Windows.

### v1.24 — Honest portfolio (audit #36)

The fixes from the portfolio data audit ([#36](https://github.com/fmicalizzi/moolmesh/issues/36)), shipped together so the numbers change once:

- **Per-edge activity clock** ([#56](https://github.com/fmicalizzi/moolmesh/issues/56)): a project is dated by its own edges, not by the latest activity of any session that touched it.
- **Totals follow state** ([#57](https://github.com/fmicalizzi/moolmesh/issues/57)): nested sub-folders and materials count in a project's totals (distinct sessions).
- **Shell commands are not folders** ([#58](https://github.com/fmicalizzi/moolmesh/issues/58)): attribution ignores `file_path` on shell tools, and shell-only edges are removed.
- **Install-day OpenCode rows** ([#61](https://github.com/fmicalizzi/moolmesh/issues/61)) are dated by their event time.
- **Noise out of projects:** temp/system folders and app bundles are "unclassified" (still visible).
- A one-time cursor reset re-derives everything on the daemon's first cycle.
- **v1.24.1** ([#65](https://github.com/fmicalizzi/moolmesh/issues/65)): hotfix. Codex sub-agent sessions no longer crash ingestion, writes always roll back, watcher threads can't die silently (catch, quarantine, self-restart), and `/health` reports per-watcher state with a `degraded` status.

### v1.25 — Pi provider + provider template

- **Pi** ([#66](https://github.com/fmicalizzi/moolmesh/issues/66)) joins Claude Code, Codex, OpenCode, Qwen and Cursor: a tree-aware incremental parser (all branches, deduped by id), file paths for workspace attribution, tokens and cost, registered in the daemon, backfill, catch-up, CLI/MCP and the dashboard.
- **Provider template:** `docs/PROVIDERS.md` plus a provider contract test, so the next providers (Aider, Goose…) are cheaper to add.
- Shell commands are never stored as file paths (all providers); container-internal roots (`/app`…) are "unclassified" ([#64](https://github.com/fmicalizzi/moolmesh/issues/64)); README "Updating" with `--no-cache-dir` ([#63](https://github.com/fmicalizzi/moolmesh/issues/63)).

### v1.26 — Team & order

The rest of the audit decisions ([#36](https://github.com/fmicalizzi/moolmesh/issues/36)):
- a "· equipo" mark when only other people's commits keep a project hot (`[user] emails`; nothing per person exposed);
- registered-but-inactive repos folded, plus "no medido" ([#60](https://github.com/fmicalizzi/moolmesh/issues/60));
- local-config ordering: `project_aliases` (including container paths, [#64](https://github.com/fmicalizzi/moolmesh/issues/64)), `reference_containers`, `temporary_containers`;
- a majority-org client rung;
- full-history `mool repo sync --all-registered --all`, with "desde <fecha>" labels while history is partial ([#59](https://github.com/fmicalizzi/moolmesh/issues/59)).

- **v1.26.1** ([#71](https://github.com/fmicalizzi/moolmesh/issues/71), [#41](https://github.com/fmicalizzi/moolmesh/issues/41), [#69](https://github.com/fmicalizzi/moolmesh/issues/69)): install fixes. `mool mcp setup --dry-run` no longer changes anything and the Claude Code registration passes `--` before the server command; `uv tool` installs get a working `mcp` install path; GitHub remotes with a trailing slash or a dot in the name now register, and a 404/403 during full sync says so.

- **v1.26.2** ([#70](https://github.com/fmicalizzi/moolmesh/issues/70), [#72](https://github.com/fmicalizzi/moolmesh/issues/72)): honest MCP servers. A server notices when the installed version no longer matches the code it is running (new `get_server_info` tool, `stale_server` on dict results) and `mool doctor` lists live servers and flags stale ones; `--install-deps` failures exit 1, single-repo full sync says why GitHub failed, and MCP client configs are read and written as UTF-8 and never overwritten when unreadable.

- **v1.27.0** ([#74](https://github.com/fmicalizzi/moolmesh/issues/74)): **Antigravity CLI** provider. Reads `transcript.jsonl` per conversation plus session metadata from `conversation_summaries.db` (CLI rows only); subagents linked to their parent; file tools give absolute `file_path`; registered across daemon, backfill, catch-up, CLI/MCP filters and the dashboard. Model, tokens and cost stay empty in v1.

- **v1.27.1** ([#75](https://github.com/fmicalizzi/moolmesh/issues/75), [#78](https://github.com/fmicalizzi/moolmesh/issues/78)): OpenCode no longer loses streamed text. The cursor waits for parts that are still streaming and no longer skips everything past 500 new parts per poll; `mool backfill --reparse opencode` recovers the replies, reasoning and tool details stored without text (and sessions that never arrived). OpenCode file tools now give full `file_path` values. On Windows, git/gh subprocesses of the daemon no longer flash console windows.

- **v1.27.2** ([#76](https://github.com/fmicalizzi/moolmesh/issues/76)): the daemon survives a reboot. `mool daemon install` registers it with launchd, systemd `--user` or Task Scheduler (opt-in, never overwrites a hand-written file, always in the foreground); start/stop/restart then go through the supervisor. MCP portfolio tools, `get_server_info`, every dashboard page and `mool doctor` flag stale data measured from the last git and GitHub API syncs (`[daemon] stale_after_minutes`). `daemon.log` is bounded at 10 MB.

- **v1.28.0** ([#81](https://github.com/fmicalizzi/moolmesh/issues/81), [#79](https://github.com/fmicalizzi/moolmesh/issues/79)): one definition of the local day (`[user] timezone`, DST-aware) shared by digests, the workspace rollup and the portfolio; `get_portfolio_production` adds `merged_prs_window` / `closed_issues_window`. OpenCode timestamps are UTC (stable fingerprints) and its session times ISO.

- **v1.28.1** ([#52](https://github.com/fmicalizzi/moolmesh/issues/52), [#54](https://github.com/fmicalizzi/moolmesh/issues/54), [#62](https://github.com/fmicalizzi/moolmesh/issues/62), [#67](https://github.com/fmicalizzi/moolmesh/issues/67)): observe robustness. Streaming incremental reads, a per-event full-text cap, realpath Codex discovery, placeholder-aware live watcher, pruned backups; zero-footprint reads of closed WAL provider DBs; history is history on any ingest path; `events.entry_id` keeps parallel identical events apart.

- **v1.29.0** ([#80](https://github.com/fmicalizzi/moolmesh/issues/80)): per-PR additions, deletions, changed files and qualified closing references (`owner/repo#n`) in the GitHub cache, filled by the poll for new/updated PRs and by `mool repo backfill-pr-stats` for older ones.

- **v1.29.1** ([#96](https://github.com/fmicalizzi/moolmesh/issues/96)): `daemon stop` waits for the process to exit and `start` waits out a shutdown; shutdown under a second; concurrent stop/start never orphans the daemon.

- **v1.30.0** ([#93](https://github.com/fmicalizzi/moolmesh/issues/93), [#94](https://github.com/fmicalizzi/moolmesh/issues/94), [#95](https://github.com/fmicalizzi/moolmesh/issues/95)): board repos (issues-only backlogs), remote-only repos with identity by GitHub id and `repo add --owner`, owner aliases, a shared client registry and excluded repos.

- **v1.31.0** ([#82](https://github.com/fmicalizzi/moolmesh/issues/82), [#101](https://github.com/fmicalizzi/moolmesh/issues/101)): versioned snapshot export (`mool snapshot export`, MCP `get_snapshot`, schema v1 under `docs/schema/`) as the contract for complementary tools; events caught up after a pre-v1.28.1 outage re-dated to their own days.

- **v1.31.1** ([#107](https://github.com/fmicalizzi/moolmesh/issues/107), [#108](https://github.com/fmicalizzi/moolmesh/issues/108)): every module logs under `hub.*` so migration and backup lines reach the daemon log; `daemon start`/`restart` wait out a slow first start (a migration backup) instead of reporting a false error.

- **v1.31.2** ([#111](https://github.com/fmicalizzi/moolmesh/issues/111)): `daemon start` tells a daemon that is still starting from one that is shutting down, and waits for the first instead of reporting "still shutting down".

- **v1.32.0** ([#114](https://github.com/fmicalizzi/moolmesh/issues/114), #101 cause 2): the portfolio production strip counts a session on every local day it worked a project; range totals count distinct sessions.

- **v1.33.0** ([#67](https://github.com/fmicalizzi/moolmesh/issues/67), [#52](https://github.com/fmicalizzi/moolmesh/issues/52), [#46](https://github.com/fmicalizzi/moolmesh/issues/46), [#47](https://github.com/fmicalizzi/moolmesh/issues/47), [#48](https://github.com/fmicalizzi/moolmesh/issues/48), [#49](https://github.com/fmicalizzi/moolmesh/issues/49), [#77](https://github.com/fmicalizzi/moolmesh/issues/77)): active branch of tree sessions in export and MCP (`events.parent_id`); `mool mcp setup antigravity`; resolver skips cloud placeholders; `search_events` by event time; orphan workspaces pruned; Codex per-turn cwd and Windows paths; tool stats count calls and "files" exclude cwd edges; shutdown and accessibility cleanups.

- **v1.34.0** ([#122](https://github.com/fmicalizzi/moolmesh/issues/122), [#123](https://github.com/fmicalizzi/moolmesh/issues/123)): explicit marker for per-directory extra events (Codex, Pi); Qwen active branch; days worked next to touches in the rollup views.

- **v1.34.1** ([#127](https://github.com/fmicalizzi/moolmesh/issues/127)): the active-branch view no longer hides parallel tool results of Claude and Qwen sessions.

- **v1.34.2** ([#131](https://github.com/fmicalizzi/moolmesh/issues/131), [#132](https://github.com/fmicalizzi/moolmesh/issues/132)): an outage catch-up's live rows count on their own day; `mool export` writes JSON to `--output` and never stops at 500 events.

- **v1.34.3** ([#130](https://github.com/fmicalizzi/moolmesh/issues/130), [#136](https://github.com/fmicalizzi/moolmesh/issues/136)): migrations applied by the CLI or an MCP server are logged in `hub.log`; a failing re-derivation keeps its first backup.

- **v1.35.0** ([#83](https://github.com/fmicalizzi/moolmesh/issues/83), [#77](https://github.com/fmicalizzi/moolmesh/issues/77)): opt-in per-contributor breakdown in the portfolio and digests (`[team]`); Antigravity desktop app / IDE read too. Per-device effort for mool-ops: design in [#140](https://github.com/fmicalizzi/moolmesh/issues/140).

- **v1.36.0** ([#140](https://github.com/fmicalizzi/moolmesh/issues/140)): opt-in device identity (`mool device init`) and per-device effort export (`mool effort export`) for mool-ops, deny-by-default.

- **v1.36.1** ([#146](https://github.com/fmicalizzi/moolmesh/issues/146)): the snapshot always names its zone (system IANA name when `[user] timezone` is unset).

- **v1.36.2** (docs only): README / README.es parity, one Updating section, roadmap through v1.36, CLI and MCP reference checked against the real commands; a per-release documentation checklist in `AGENTS.md`.

- **v1.36.3** ([#149](https://github.com/fmicalizzi/moolmesh/issues/149), [#152](https://github.com/fmicalizzi/moolmesh/issues/152), [#153](https://github.com/fmicalizzi/moolmesh/issues/153)): removed git worktrees keep counting toward their repo; the README reaches PyPI; `mool query` / `mool sessions` answer with JSON instead of a traceback on a clean install.
- **v1.36.4** ([#156](https://github.com/fmicalizzi/moolmesh/issues/156)): `mool snapshot export` and `mool effort export` messages in English; reasons and exit codes unchanged.
- **v1.36.5** ([#161](https://github.com/fmicalizzi/moolmesh/issues/161)): removed worktrees fold into their repo from the full `git worktree add`; Linux scratchpads and agents' throwaway repos are no longer projects; `mool device` output in English.
- **v1.36.6** ([#165](https://github.com/fmicalizzi/moolmesh/issues/165)): the #161 evidence scan no longer breaks the attribution cycle on machines with Codex sub-agent sessions.
- **v1.36.7**: documentation pass ("How it looks", relation to mool-ops in both READMEs); the worktree recovery log counts folders already registered (#161, #149).
- **v1.37.0**: tmux observer (`/tmux`, `mool tmux status|serve|demo`, MCP `get_tmux_overview`): read-only local/SSH panes with a two-axis light (activity + attention), review only for your own instructions (rule A, 1 h), red for permission prompts, errors, stuck panes and questions for the user, a live activity panel with 24 h history, an optional `@mool-role`, a TOML pattern registry per agent and optional OpenAI-compatible LLM phrases (local or cloud as opt-in). Its own `tmux.db`; off by default. See [`docs/TMUX.md`](docs/TMUX.md).
- **v1.37.1** ([#170](https://github.com/fmicalizzi/moolmesh/issues/170)): security hardening (digest Markdown and page data escaped, no wildcard CORS, `Host` check with `[dashboard] allowed_hosts`, `/api/generate-reports` by POST, `mool doctor` exits 1 on a failed check); `[tmux] privacy = shared | own | off` and a machine filter in the live panel.
- **v1.38.0**: `/tmux` UX — an attention board as an alternative view (Te necesita / Para revisar / Trabajando / Quietos), columns (auto/1–5) and density (comfortable/compact/minimal) saved per browser, keyboard shortcuts with a help dialog, local search and `#pane=` deep links, time in state for red/amber/working panes (`state_since_s`), `provider` and `unchanged_since_s` in `/api/tmux`, a shorter live panel (collapsible filters, phrases chip, grouped transitions), and the live panel no longer covers the header and the attention filter.
- **v1.39.0**: `/api/tmux` for agents — `?light=`, `?attention=1` and `?host=` filters (AND, empty levels pruned, global `counts`, a `filter` echo) with `400` JSON errors for invalid queries, a JSON Schema at `/api/tmux/schema` linked as `schema_url` (enums from the code, window vs pane colour fields), one filtering function shared with the MCP tool, and query strings no longer answer 404 in the daemon. `version` stays `1`.
- **v1.39.1**: REST quota fix. The milestones poll sends `If-None-Match` (an unchanged repo answers `304` and spends nothing; before, 53 repos cost ~3,180 charged requests an hour, most of the 5,000 limit), the issues poll stops paging at items already seen, and `[github]` gains `issues_interval_seconds`, `milestones_interval_seconds` and an optional `min_remaining` pause.
- **v1.40.0**: MoolMesh as a coordination data source. `github.db` keeps complete Projects v2 boards, references and status history, exported through `mool activity export` (`activity.v1` 1.1) and read-only MCP tools; per-owner tokens, container mode and remote commits. Everything that spends extra quota or disk is off by default (`[github] board_fields`, `references`, `status_history`), so a default install asks GitHub for the same or fewer requests than 1.39.1. Also: Projects quota work, a `min_remaining` pause, `--no-harvest`, case-insensitive rate-limit and ETag headers, and the P0 fixes (Pulse counts issues only, real UTC "last N hours", Timeline "Today", `status`/`doctor` use the daemon's real port). Migrations 9–14 are additive.
- **v1.40.1**: GraphQL quota fix for the default Projects read. Unchanged boards are skipped with the batched `updatedAt` check (and read in full every `project_full_refresh_minutes`, 30 by default) also with `board_fields = false`: an unchanged board costs ~1 point per cycle and no card pages. Measured on a 28-repo, 3-board install: ~1,150 → ~280 points/hour, same 60 s freshness.
- **v1.41.0**: Daily with local models. A `qwen_local` digest LLM provider (ordered tailnet/local servers, failover only on network error/502/503/timeout, never to another provider, per-server concurrency cap, thinking off, non-local URLs rejected), `mool digest backfill` (resumable, skips existing L3, own per-server cap, dry-run, timing report), Spanish prompts that forbid inventing and speculating and name real PRs/issues, weekly continuity, and prompt masking under `hide_project_names` and for non-local providers; `force=1` no longer downgrades an L3.
- **v1.42.0**: Digest export. `mool digest export` writes the digests already stored (it never calls the LLM) as `moolmesh.digest.v1` `.md`/`.json` per repo and period, with a JSON Schema; atomic and idempotent by content hash, one `exported_at` per pair, injective `owner__repo` folders, and masked under `hide_project_names` (narrative included).
- **v1.43.0**: tmux for the Command Center and Portfolio identity. Pane `role_label` from `@rol`; window summary v2 (`summary_bullets`, `summary_full`, revision/pending/error metadata, per-read `highlights`) from one JSON LLM call with a deterministic fallback, debounced regeneration and global caps, facts only; `mool tmux privacy-check` and `[tmux] privacy_match = "segment"`; read-time Portfolio identity fixes (stale `git_root` folded into its `git_remote`, worktrees to their repo, system paths and reference containers never projects).
- **v1.44.0**: Cloud LLM servers for the tmux layer. Per-server fixed `headers` (secret-like names rejected), a stable per-conversation `session_header` (prefix + salted hash per window or pane, no names), `thinking_kwargs` (`chat_template_kwargs` only to local servers by default) and readable 429/403 errors without the key; control characters no longer break `config.toml`.

---

## Planned

> Strategy lives in [`VISION_ROADMAP.md`](VISION_ROADMAP.md) (español: [`VISION_ROADMAP.es.md`](VISION_ROADMAP.es.md)); this is the tactical log. Version numbers below are indicative, not committed.

### Tmux observer — next

Delivered in `v1.37.0`, with the view's UX pass in `v1.38.0` and the agent API (filters and schema) in `v1.39.0` (see Delivered above). Next, from [`docs/TMUX-decisions.md`](docs/TMUX-decisions.md): the LLM confirming doubtful "question for the user" cases in the same phrase call, a screen fallback for panes without a mapped session, and real-screen verification of the agents still marked `verificado = false`, keeping the time in state across restarts, and grouping related panes (an orchestrator and its workers).

### Workspace axis (new direction — VISION §6)

Recover the project-first model of MoolMesh's root and add **direct folder observation**, so work is legible beyond agent sessions — materials-gathering folders, non-CLI agents, non-software projects. A multi-release arc:

- **Phase A — `path → workspace` resolver** over already-persisted `file_path` / `cwd`: correct multi-project attribution of agent work (M:N). Additive; does not touch `linker.py`. **Delivered in `v1.10.0`; see Delivered above.**
- **Phase B — filesystem watcher** with marked roots + bounded scan + excludes; its own `workspace.db` (protects the `events.db` hot path / SSE). **Delivered in `v1.11.0`; see Delivered above.**
- **Phase C — portfolio rollup** + `delivery_candidate` (surfaced as candidate-with-confidence, never as fact). **Delivered in `v1.12.0`; see Delivered above.**
- **Phase D — cross-machine aggregation** (opt-in, Wakapi-style split; deferred).

Indicative release mapping (features = minor bumps; each phase independently shippable per its issue's Definition of Done): Phase A → `v1.10.0` ([#20](https://github.com/fmicalizzi/moolmesh/issues/20), **delivered**; see Delivered above), Phase B → `v1.11.0` ([#21](https://github.com/fmicalizzi/moolmesh/issues/21), **delivered**; see Delivered above), Phase C → `v1.12.0` ([#22](https://github.com/fmicalizzi/moolmesh/issues/22), **delivered**; see Delivered above), Phase D → `v2.x`. Preceded by the Observe-hygiene line (delivered in `v1.9.0`; see Delivered above). Standard flow: AGENTS.md §7 + CI `preflight`. Epic: [#19](https://github.com/fmicalizzi/moolmesh/issues/19).

### Project Intelligence (epic #26) — ✅ complete

From *effort* to *outcome* — the loose portfolio follow-ups (#24 Stage 3, #25) unified into one model here. **All three units are delivered:** Unit 1 (outcome layer + folder-monitoring flag, #27) in `v1.15.0`, Unit 2 (derived project state, #28, absorbing #25) in `v1.16.0`, and Unit 3 (unified client/org hierarchy, #29, absorbing #24 Stage 3) in `v1.17.0` — see Delivered above. The epic is closed.

Deferred out of the epic:

- **Container split** ([#30](https://github.com/fmicalizzi/moolmesh/issues/30)): decompose a shared-workspace node (`SHARED-WORKSPACE`) into its distinct child projects/clients — needs re-anchoring at the resolver layer, so it is a separate follow-up rather than part of #29. **Closed as won't-do for now** (owner decision, 2026-09-19): the case behind it was not a structure that generalizes.
- **Team/org visibility** — deferred to `v2.x` Org-Scale: the outcome data is inherently multi-actor and the model already carries contributors latently (counted contributor-agnostic today); not built now — the largest privacy surface.

(#24 and #25 were folded into this epic and closed as superseded.)

### Operations tracking (mool-ops, [#84](https://github.com/fmicalizzi/moolmesh/issues/84))

A coordinator's view of an organization's delivery — what was delivered, by whom and when, across all its repos — proposed from a real multi-repo use case ([`docs/proposals/mool-ops/`](docs/proposals/mool-ops/DECISIONS.md)). The engine (chained snapshots, organization registry, round reports in a private data repo) is a **companion package**, because it needs CI, a GitHub App and writes that MoolMesh core does not do. **The core gaps are all shipped:** stale-data flag + autostart (#76, `v1.27.2`), local day and time windows (#81, `v1.28.0`), per-PR stats (#80, `v1.29.0`), board and remote-only repos and clients spanning several owners (#93, #94, #95, `v1.30.0`), a versioned snapshot export as the engine's contract (#82, `v1.31.0`), an opt-in per-contributor breakdown (#83, `v1.35.0`) and per-device effort export (#140, `v1.36.0`). The engine lives in its own repo (`fmicalizzi/mool-ops`, private until its first release) and reads MoolMesh only through `mool snapshot export` and `mool effort export`, never its SQLite files.

### Coordination data — views (after v1.40)

Coordination data lands in v1.40 as an opt-in, read-only data source (contract `coordination.v1` 1.1, `activity.v1` 1.1); these views come after it.

- **Project Pulse — overdue and epic progress (after v1.40):** show overdue cards and open issues (using the board date field) and epic → sub-issue closed/total progress from the coordination tables, read-only over `github.db`, with the shared filter bar and the single project identity / privacy model (COHERENCIA points 1 and 2). Only when the coordination data options are enabled.
- **Code Timeline — status changes as events (after v1.40):** surface `github_issue_events` (`closed`/`reopened`/`status_changed`) on the Timeline as dated events with their provenance (`timeline`/`graphql`/`diff`), behind the same shared filter bar.
- **Coordination views kept private (dev/coordinacion-auditoria):** the `/coordination` audit screen is not shipped in 1.40; revisit it as focused Pulse/Timeline aggregates once the owner decisions on the shared filter bar, project identity and the `hide_project_names` privacy model (P0 (1)) land.
- **Projects list cache (after v1.40.1):** with unchanged boards skipped, the per-repo `projectsV2` list queries (10-minute cache) are now about 60% of the remaining GraphQL cost (~170 of ~280 points/hour with 28 repos); cache the lists longer or refresh them in one batched query, keeping new boards visible within a bounded delay.

### Digests with local models (after v1.41.0)

- **Raw key files for `qwen_local` (minor):** `key_file` without `key_var` should read the whole file (stripped) as the key, so a one-line key file works without the `NAME=value` format. Today `read_key` needs `key_var` and a `.env`-style line; the workaround is to write the file as `NAME=value` and set `key_var`.

### Provider pipeline (Breadth — VISION §5)

Low-effort first: **Aider**, **Pi**, **Goose**; autonomous agents (Hermes, Odysseus) after schema confirmation; Copilot CLI once its format is confirmed. Enabler first: a provider template + auto-detection so a provider is only its quartet. The Workspace filesystem floor (Phase B) gives never-seen agents baseline output visibility for free — lowering the cost of every future provider.

---

## Future

### v2.0 — Autonomous Agent Support

Interactive coding agents (Claude, Codex) have clear session boundaries: a conversation starts and ends. Autonomous agents (Hermes, Odyssey, Goose) break this model:

- Sessions may last hours or days
- No human-in-the-loop — the "conversation" is internal decisions and tool calls
- The concept of "session" may map to a task, a run, or a pipeline stage

**Open questions:**
- What constitutes a "session" for an always-on agent?
- Where do autonomous agents store their execution logs?
- What is the right granularity for event capture?

**Technical approach**: the existing `UnifiedEvent` model already supports the event types these agents would generate (tool_use, tool_result, thinking, summary). The challenge is parser-level: understanding each agent's log format and mapping it to our model.

| Agent | Log format | Complexity |
|-------|-----------|-----------|
| **Hermes** | TBD — needs investigation | Medium-High |
| **Odyssey** | TBD | Medium-High |
| **Goose** | TBD | Medium |

### v2.x — Organization-Scale Observability

> Converges with **Workspace Phase D** (VISION §6): the cross-machine, multi-user horizon. Local capture stays untouched; aggregation is an opt-in, self-hosted tier keyed by `git-remote` identity.

- Cross-repo model usage analytics
- Team-level dashboards: who is using what AI, where, and at what cost
- Multi-user support with authentication
- Remote dashboard access (reverse proxy + auth layer)
- Webhook/alert integration: notify when token spend exceeds thresholds

---

## Design Principles (what we won't do)

- **No cloud dependency** — MoolMesh runs entirely on your machine. Your telemetry stays yours.
- **No external dependencies** — Python 3.11+ stdlib + SQLite. No pip install surprises.
- **No breaking the hot path** — new features (full text, search, linking) use separate tables. The SSE stream and dashboard stay fast.
- **No provider lock-in** — every provider is a pluggable set of 4 files. Adding one doesn't change the others.

---

## Contributing

Want to add a provider or feature? Open an issue to discuss the approach before submitting a PR. See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.
