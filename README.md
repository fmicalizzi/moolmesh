<p align="center">
  <img src="https://raw.githubusercontent.com/fmicalizzi/moolmesh/main/docs/cli-banner.svg" alt="MoolMesh CLI" width="560">
</p>

# MoolMesh

**The context mesh for autonomous agents.**

Unified observability, telemetry, and inter-agent coordination — running entirely on your machine.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/fmicalizzi/moolmesh/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://python.org)
[![Tests: 3500 passing](https://img.shields.io/badge/Tests-3500%20passing-green.svg)](#development)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-brightgreen.svg)](#)
[![PyPI](https://img.shields.io/pypi/v/moolmesh.svg)](https://pypi.org/project/moolmesh/)
[![Español](https://img.shields.io/badge/Docs-Espa%C3%B1ol-orange.svg)](https://github.com/fmicalizzi/moolmesh/blob/main/README.es.md)

---

## Why MoolMesh?

Modern software development isn't human-to-keyboard anymore. It's an ecosystem of AI agents working in parallel — each with its own logs, token counters, and reasoning traces, all locked in separate silos.

When Claude Code gets stuck in a loop, your other agents don't know. When you spend tokens across several providers, you can't see which git commit justified it. When your team uses different AI tools on the same repo, nobody has the full picture.

**MoolMesh congregates what is scattered.** It auto-discovers sessions from every major AI coding agent, normalizes them into a single queryable database, and exposes that state to both humans (via a dashboard) and machines (via MCP).

Read our [Philosophy](https://github.com/fmicalizzi/moolmesh/blob/main/PHILOSOPHY.md) to understand the dual axiom behind MoolMesh: **Human-First & Agent-First**.

---

## What You Get

Four views in a single browser tab:

| View | What it shows |
|------|---------------|
| **AI Sessions** | Live event feed from all agents — messages, tool calls, token usage, models |
| **Analytics** | Token consumption by provider, hourly activity, top tools, top projects |
| **Project Pulse** | PR kanban, issues list, milestones, GitHub Projects v2 board |
| **Code Timeline** | Commit feed, author stats, hot files, daily/weekly digest narratives |

Plus a **MCP server** that lets other AI agents query your session data programmatically — enabling agent-to-agent supervision and orchestration.

---

## How it looks

Everything runs on your machine; nothing is sent anywhere.

| What | What you see | Where to look |
|------|--------------|---------------|
| **Dashboard** | The four views above, live (Server-Sent Events) | `mool daemon start`, then <http://localhost:5200> ([Start](#start)) |
| **Tmux** | Every tmux pane, local or on your SSH hosts, with a two-axis status (activity + attention), rule A amber with review expiry, optional `@mool-role`, its category shape, a short LLM phrase (local or opt-in cloud), exact/probable agent mapping, a resizable live activity panel, an attention board, per-browser columns and density, keyboard shortcuts, search and deep links, and its redacted tail on click | The `/tmux` view (`[tmux] enabled = true`), `mool tmux serve` or `mool tmux demo` ([Tmux observer](#tmux-observer)) |
| **Portfolio** | Every workspace your agents, the filesystem or git touched, hot first, with delivery candidates (a candidate, never a fact) | The `/portfolio` view of the dashboard, or `mool workspace portfolio` ([Workspace](#workspace-observe-the-work-not-just-the-sessions)) |
| **`mool` CLI** | Sessions, transcripts, repos, snapshots and JSON for scripts and agents | `mool --help`, `mool <command> --help` ([CLI Reference](#cli-reference)) |
| **MCP** | The same data as tools for other agents (read-only) | `mool mcp setup claude-code` (or another target) ([MCP Server](#mcp-server-inter-agent-api)) |
| **Digests** | Daily and weekly narratives per repo | The Code Timeline view ([Digest Narratives](#digest-narratives)) |
| **Batch reports** | Markdown analysis reports | `mool report auto`, written to `~/.moolmesh/reports/` ([Batch Reports](#batch-reports)) |
| **Exports for mool-ops** | Versioned JSON of a repo's delivery and of a device's effort | `mool snapshot export`, `mool effort export` ([Relation to mool-ops](#relation-to-mool-ops)) |

---

## Quick Start

### Install

**Requires Python 3.11 or later.** MoolMesh uses `match/case`, `tomllib`, and other features that don't exist in earlier versions. Python 3.10 reached end-of-life in October 2026.

```bash
# Recommended — isolated install, global command
pipx install moolmesh

# Or with pip (inside a virtual environment)
pip install moolmesh
```

> **Note:** On modern Linux (Ubuntu 22.04+, Debian 12+, Fedora 38+),
> `pip install` outside a virtual environment is blocked by
> [PEP 668](https://peps.python.org/pep-0668/). Use `pipx` instead,
> or create a venv first:
> ```bash
> python3 -m venv ~/.venvs/moolmesh && source ~/.venvs/moolmesh/bin/activate
> pip install moolmesh
> ```

### Windows

```powershell
# Recommended — handles PATH and dependencies automatically
uv tool install moolmesh

# Alternative
pipx install moolmesh

# Or with pip (may need to add Scripts to PATH)
pip install moolmesh
```

If `mool` is not found after installing with pip, add the Scripts directory to your PATH:

```powershell
pip show -f moolmesh | findstr Scripts
$env:PATH += ";C:\Users\YourUser\AppData\Local\...\Scripts"
```

### Start

```bash
# Foreground (blocks the terminal)
mool dashboard

# Background daemon (recommended — keeps running after you close the terminal)
mool daemon start
# → open http://localhost:5200
```

The daemon runs on all platforms (macOS, Linux, Windows). Use `mool daemon stop` to stop it, `mool daemon status` to check (it exits 1 when a watcher is degraded). The daemon records its real host/port next to the pidfile, so `mool status` and `mool doctor` probe the actual port (also after `mool daemon start --port P`) and only accept `/health` when its `pid` matches the pidfile.

`mool daemon stop` returns only once the process has exited; after 30 s it reports "still shutting down (PID N)" and exits 1. `mool daemon start`/`restart` wait for a daemon that is still shutting down, and for one that is still starting (for example, while a migration backs up a database: a one-time `starting (migrating databases?) …` notice past 10 s, up to 180 s), so a stop followed by a start never leaves it down.

That's it. MoolMesh auto-discovers your AI sessions immediately. No configuration needed.

> **Running from source:**
> ```bash
> git clone https://github.com/fmicalizzi/moolmesh.git
> cd moolmesh
>
> # macOS / Linux
> python3 -m venv .venv && source .venv/bin/activate
>
> # Windows (PowerShell)
> python -m venv .venv; .venv\Scripts\Activate.ps1
>
> pip install -e ".[dev]"
> mool dashboard
> ```

### Run at login

`mool daemon start` does not survive a reboot. To have the daemon come back on
its own, register it with your OS supervisor (opt-in, nothing is installed by
default):

```bash
mool daemon install            # register + start now (localhost:5200)
mool daemon install --host 0.0.0.0 --port 5200
mool daemon install --dry-run  # print the file and commands, change nothing
mool daemon uninstall          # remove exactly what install created
```

| OS | Mechanism | File |
|----|-----------|------|
| macOS | LaunchAgent, label `dev.moolmesh.daemon` (`launchctl bootstrap gui/<uid>`; falls back to `load -w`) | `~/Library/LaunchAgents/dev.moolmesh.daemon.plist` |
| Linux | systemd `--user` unit (`Restart=on-failure`, logs in `journalctl --user -u moolmesh.service`) | `~/.config/systemd/user/moolmesh.service` |
| Windows | Task Scheduler task `MoolMesh` at logon, with `pythonw.exe` (no console) | record in `~/.moolmesh/autostart-task.json` |

- The supervised process always runs `python -m hub.cli daemon start --foreground`
  with the interpreter you installed from, and the `PATH` of the install moment
  (launchd and systemd start with a minimal one; without `gh` on it the GitHub
  sync would lose its token). Reinstalled or moved MoolMesh? Run
  `mool daemon install` again — `mool doctor` flags a registration whose
  interpreter no longer exists.
- With the autostart installed, `mool daemon start|stop|restart` go through the
  supervisor (`systemctl --user …`, `launchctl kickstart/kill`, `schtasks /Run`),
  so there is never a second daemon next to the supervised one.
- `install` never overwrites a file it did not create (e.g. a hand-written
  `moolmesh.service`): it exits 1 and shows the diff. `--force` replaces it after
  saving a `.bak-<date>` copy (for launchd the copy goes to `~/.moolmesh/`).
- **Linux:** without *linger* a user unit only starts after you log in.
  `install` checks `loginctl show-user "$USER" -p Linger` and, if it is off,
  tells you to run `loginctl enable-linger "$USER"` (it never runs it for you).

**Stale data.** MCP tools that read the portfolio (`get_portfolio_grouped`,
`get_portfolio_production`) and `get_server_info` carry a `freshness` block —
`daemon_running`, `last_git_sync_at`, `last_github_sync_at`, `repos_stale`,
`last_ingest_at`, `data_age_seconds`, `stale` — plus a top-level `stale: true`
when the daemon is down or the last git / GitHub API sync is older than
`[daemon] stale_after_minutes` (default 60) in `~/.moolmesh/config.toml`. The
dashboard shows a banner on every page in that case, and `mool doctor` prints a
freshness line. `daemon.log` is rotated to `daemon.log.1` past 10 MB.

**Storage bounds.** The full text stored per event (a tool's output, a long
message) is capped at `[daemon] full_text_max_chars` characters (default
256000; `0` = no cap): over it MoolMesh keeps the head and the tail around a
`[… N caracteres omitidos por MoolMesh …]` marker, so a 20 MB tool output can no
longer bloat `events.db`. The cap applies to new rows; text stored earlier is
left as is.

**History is history on any path.** An event whose own time is older than the
12 h live window when MoolMesh first reads it is stored as history
(`events.historical = 1`), whether it came from the live watcher, the startup
catch-up or `mool backfill`: the first read of an OpenCode or Cursor database
(months of sessions) no longer floods the live feed and SSE, and the lines a
resumed Claude session replays with their original dates stay out of "recent";
its new messages are live as usual.

**Backups.** Before rewriting existing rows, migrations and `mool backfill
--reparse` copy the database to `~/.moolmesh/backups/`; only the newest 5
`events-*` and 5 `workspace-*` copies are kept (older ones are deleted after
each new backup, never the one just made).

**Local day.** Digests, the workspace rollup and `get_portfolio_production`
share one definition of "which day": the zone in `[user] timezone` (an IANA
name such as `"America/Costa_Rica"`; unset = the system zone; an unknown name
falls back to the system zone with a warning in the log). A PR merged at 01:00
UTC is in the previous day's digest at UTC-6. `get_portfolio_production(days)`
returns `merged_prs_window` and `closed_issues_window` (merged / closed on a
local day of the window) next to the all-time `merged_prs` and `closed_issues`.

**Days worked.** The production strip counts a session on every local day it
had events on a project, not only on its last one: a session resumed over three
days lights three days. Each day counts distinct sessions; `sessions` counts
distinct sessions in the window (never the sum of the days) and `active_days`
the distinct days. The days live in `workspace.db` (`edge_active_days`). The
first daemon pass after the upgrade fills them from `events.db`, after a backup
of `workspace.db`; changing `[user] timezone` re-derives them the same way. A
session whose events are no longer in `events.db` is dated by its last event,
as before.

**GitHub-only production (change 9).** Followed repos that have cached GitHub
data (issues or PRs, merged or not) appear in `get_portfolio_production` (MCP
and `/api/workspace/portfolio/production`) even when they have no local agent
sessions: effort is `0`, outcome (`merged_prs`, `closed_issues`, `open_issues`,
and the window counts) is the real cached value, and the row carries
`sessions_measurable: false` with `sessions_basis: "no_local_sessions"` — never
a silent zero. This also works in `github_only` containers where `workspace.db`
has no sessions or does not exist. Rows for projects that do have local sessions
are unchanged (no new keys). With `[team] per_contributor = true` those rows
carry the same `contributors` / `contributors_bots` breakdown.

The rollup views (`get_portfolio`, `get_portfolio_grouped` and its client tier,
`mool workspace portfolio`, the `/portfolio` rows) carry the same figures next
to the touches, additively: `sessions_worked` (distinct sessions) and
`days_worked` (distinct local days) in the window — a client unions the
sessions and days of its projects, so a session shared by two projects counts
once. `days_worked_basis` says where they came from: `edge_active_days`, or
`rollup` when the table is missing or bucketed in another zone (then
`days_worked` is `active_days` and `sessions_worked` is `null`).
`session_touches` and `active_days` keep their meaning. The CLI shows
`Nd (Nd/Mses worked)`.

**Removed worktrees.** Work done in a git worktree counts toward its repo after
the worktree is removed. MoolMesh records each git root it sees on disk
(`known_git_roots` in `workspace.db`; a linked worktree also records its main
checkout), and a directory under a recorded root that no longer exists keeps
that identity instead of showing up as a separate repo-less project. A session
that touched both the checkout and a worktree counts once for the project. The
first daemon pass after the upgrade, after a backup of `workspace.db`, keeps
what was already attributed to a repo and folds back the removed worktrees it
has evidence for — the repo's own `.git/worktrees` entry or a
`git worktree add` a session ran from the repo — never a folder name: a deleted
folder with no such evidence stays as it is. The counts go to `hub.log`.
A `git worktree add` counts only from its full command: every provider whose
tool call carries the command (Claude, Codex, Qwen, OpenCode, Pi, Antigravity)
keeps it whole in `events.db` for a shell call that adds a worktree, so a
worktree created and removed between two polls still folds into its repo. For
history older than that, one more pass after the upgrade — again after a backup
of `workspace.db`, and resumable — reads the commands from the agents' own
session files (read only; only files that mention `worktree` are parsed). A
command whose path uses a variable or that is piped does not count, and
evidence that names two repos for one path folds nothing. No config change is
needed; `project_aliases` stays the manual fallback for history with no
evidence. The scratchpad of a session that ran inside a removed worktree folds
into the worktree's repo too.

**Stale identities, without config.** A historical `git_root` row whose exact
path now resolves to a git remote — recorded in `known_git_roots` (including a
linked worktree's repo), in a `git_remote` workspace on the same path, or on
disk today — folds into that `git_remote` project at classification time, so a
worktree counts toward its repo even when its old row had no remote; a path
claimed by two different remotes is ambiguous and never folds. A `path_hash`
row whose directory is gone resolves through the same identity memory. OS
system roots (`/etc`, `/usr`, `/var`, `/bin`, `/sbin`) are never projects for
`path_hash` or `git_root` anchors even if they hold a `.git` (a `git_remote`
checkout under `/var` or `/usr` keeps its repo), and `reference_containers`
also applies inside the harness collapse (a session whose real cwd lies inside
a reference container is `reference`, never a synthetic project). `_` and `-`
are **not** merged: `acme/widget-services` and `acme/widget_services` stay two
projects. Classification is read-layer only: it does not rewrite `workspaces`,
`workspace_rollup`, attributions or `known_git_roots` (the pending worktree
recovery pass may still register removed worktrees in `known_git_roots`).
Disabling the internal constant `FOLD_STALE_GIT_ROOTS = False` in
`hub/cache/portfolio_classifier.py` turns off all these fixes (fold, system
roots, `path_hash` identity memory and `reference_containers` in the harness
collapse) and reclassifying restores the previous classification.

**Agent scratchpads and throwaway repos.** An agent's scratchpad folds into the
project of the session that used it, on macOS (`/private/tmp/claude-<uid>/…`),
Linux (`/tmp/claude-<uid>/…`) or any other temp root (`$TMPDIR`): the shape
`<tmp>/claude-<uid>/<encoded-cwd>/<session-uuid>/` is what counts. Other folders
of the harness under `<tmp>/claude-<uid>/` are tooling, never a project. A git
repo without a remote that an agent created (`git init`) in a scratchpad folds
into the session's project the same way, and one under an OS temp root
(`/tmp`, `/private/tmp`, `/var`, `/private/var`, `/usr`) shows as a temporary
folder instead of a project. A repo with a remote is keyed by that remote and
stays its project wherever it was checked out. Nothing to configure; the next
classification pass applies it.

---

## Updating

```bash
pipx upgrade moolmesh --pip-args=--no-cache-dir         # pipx (recommended)
uv tool upgrade moolmesh --no-cache                      # uv tool
python -m pip install --upgrade --no-cache-dir moolmesh  # pip inside a virtual environment

mool daemon restart                                      # run the new version
```

`--no-cache-dir` / `--no-cache` skip the local cache: right after a release, a
cached wheel (or a lagging mirror) can make the upgrade resolve the previous
version. With a tool manager such as Scoop, use its own upgrade
(`scoop update moolmesh`).

Then **restart open agent sessions** (or their MCP servers) so they load the new
code. Every agent session keeps its own `hub.mcp_server` alive until it closes, so
it keeps serving the old version after the upgrade and `mool daemon restart`;
`mool doctor` lists the ones running old code.

**Upgrading to 1.44:** no migration. `[[tmux.llm_servers]]` gains optional `headers`, `session_header`/`session_prefix` and `thinking_kwargs`; cloud (non-local) servers no longer receive `chat_template_kwargs` by default, while local/tailnet servers keep receiving it. Using `session_header` creates a 0600 salt file in `~/.moolmesh/llm-session-salt`.

**Upgrading to 1.43:** `mool daemon restart` (and `mool tmux serve` if you use it) applies an additive migration to the `summaries` table of `tmux.db` (new columns; existing rows are kept and 1.42 can still read the migrated database). `/api/tmux` only adds optional window fields (`summary_updated_at`, `summary_revision`, `summary_pane_ids`, `summary_bullets`, `summary_full`, `summary_pending`, `summary_error`, `highlights`) and pane `role_label`; `version` stays `1`. The Portfolio may show fewer projects because duplicate keys are folded into one (the totals do not change). With `privacy = own` or `off`, `mool tmux status` in its one-shot sweep now hides what the view hides instead of always applying the shared denylist. New `[tmux]` options with defaults: `privacy_match = "substring"` (trimmed and lowercased), `summary_debounce_s = 15.0`, `summary_max_concurrent = 2`, `summary_max_per_minute = 12`.

**Upgrading to 1.42:** no migration and nothing changes for running installs;
`mool digest export` is a new, read-only command.

**Upgrading to 1.41:** no migration. If you use an external `[llm]` provider
(Ollama Cloud, OpenRouter, OpenAI…), digest prompts now reach it with repo,
owner, branch, path and title names masked even when `hide_project_names` is
off; real names go only to the new local `qwen_local` provider. To fill past
L3 narratives, see `mool digest backfill`.

**Upgrading to 1.40:** the first start applies `github.db` migrations 9–14
(additive and instant; 1.39.1 still reads the migrated database). The new
coordination data is off by default, so nothing new is fetched until you set
`[github] board_fields`, `references` or `status_history` to `true`
([`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md)).

**If you come from 1.38.0:** run `mool daemon restart` (and `mool tmux serve` if
you use it). `/api/tmux` now accepts filters and answers `400` to unknown query
parameters; a client that added its own parameters (for example a cache-buster)
must drop them. The document only gains `schema_url`.

**If you come from 1.37.1:** run `mool daemon restart` (and `mool tmux serve` if
you use it) and reload `/tmux`. The new view, column and density choices are
kept per browser and start with the previous layout; nothing else to do.

**If you come from 1.37.0:** run `mool daemon restart` (and `mool tmux serve` if
you use it). If you open the dashboard or the tmux server through a name that is
not local (a tailnet name, a LAN IP or a reverse-proxy host), add it to
`[dashboard] allowed_hosts` in `config.toml` or every request answers `421`.
The API no longer sends CORS headers: a page from another origin can no longer
read it, so use the dashboard from its own origin. `/api/generate-reports` only
accepts `POST` (with a JSON object such as `{}`), and `mool doctor` now exits
`1` when a check fails (warnings still exit `0`).

**What an upgrade does on its own.** A migration that rewrites existing rows
first copies the database to `~/.moolmesh/backups/` (the newest 5 `events-*` and
5 `workspace-*` copies are kept), and every applied migration is logged
(`Migration N applied: …`) in `daemon.log`, or in `hub.log` when the CLI or an
MCP server applied it. A first start that is busy with such a backup can take a
while; `daemon start`/`restart` wait for it (see [Start](#start)). Each
version's upgrade notes are in [CHANGELOG.md](https://github.com/fmicalizzi/moolmesh/blob/main/CHANGELOG.md).

**If you come from 1.36.x, tmux observer:** the observer stays **off by default**. Turn it on with `[tmux] enabled = true` in `config.toml` and run `mool daemon restart` (without an LLM it still works with programmatic phrases). The pattern file `~/.moolmesh/tmux-patterns.toml` is optional. A cloud LLM server is **opt-in**: it receives redacted pane content outside this machine, contradicting the zero-cloud default, and the service logs a warning at start. Open agent sessions keep their old MCP server until restarted, so restart them to load the new code. The tmux demo is `mool tmux demo` (delete it with `mool tmux demo --stop`).

**Coming from an older version** — only what still needs an action. Each item
applies if the version you are upgrading *from* is older than the one named:

- **Older than 1.26.2:** MCP servers started by 1.26.1 or earlier cannot report
  that they are stale, so `mool doctor` does not list them. Restart every open
  agent session once.
- **Older than 1.27.2:** `mool daemon start` does not survive a reboot. Register
  the daemon with `mool daemon install` (see [Run at login](#run-at-login)), from
  the pipx / uv tool install, not from a development virtualenv.
- **Older than 1.28.0, OpenCode users:** run `mool backfill --reparse opencode`
  (a simulation that writes nothing), then `mool backfill --reparse opencode --yes`
  (events.db is backed up first). It recovers the replies, reasoning and tool
  details earlier versions stored without text, and re-stores OpenCode events
  with the UTC timestamps (and fingerprints) 1.28.0 introduced.
- **Older than 1.28.1:** backups now prune themselves to the newest 5 of each
  kind; copy aside any older backup in `~/.moolmesh/backups/` you want to keep.
  Empty `-wal` / `-shm` files that earlier versions left next to a provider's
  database are not removed; delete them by hand while the provider is closed.
- **Older than 1.29.0:** PRs cached before the upgrade get their stats with
  `mool repo backfill-pr-stats --all-registered` (200 PRs per run; rerun to
  continue).
- **Older than 1.35.0, Antigravity desktop/IDE users:** run `mool backfill` to
  bring in history older than the startup catch-up window.

**Downgrading** is not supported once a newer version has migrated your
databases. In particular, versions before 1.30.0 read `kind = "remote"` and
`kind = "board"` repos as code repos: do not downgrade with such repos
registered.

**Windows:** a running daemon can lock files inside the pipx venv and make
`pipx upgrade` fail or apply only partially — stop it first
(`mool daemon stop`), upgrade, then `mool daemon start`.

---

## Production Install

For system-wide access (run `mool` from any directory):

```bash
# Recommended — isolated venv, global binary
pipx install moolmesh

# Or with pip (requires a venv on modern Python)
pip install moolmesh
```

### systemd service (Linux)

`mool daemon install` (see [Run at login](#run-at-login)) writes and manages this unit for you; the manual unit below is still supported.

`mool daemon start` works as a foreground entry point — MoolMesh auto-detects systemd and skips the double-fork:

```ini
# ~/.config/systemd/user/moolmesh.service
[Unit]
Description=MoolMesh Dashboard
After=network.target

[Service]
Type=simple
ExecStart=%h/.local/bin/mool daemon start --port 5200
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now moolmesh
systemctl --user status moolmesh
```

> **Why `Restart=always`:** according to `systemd.service(5)`, `SIGHUP`, `SIGINT`, `SIGTERM` and `SIGPIPE` count as a *clean* exit, and `Restart=on-failure` only revives non-zero exits or unclean signals. So with `Restart=on-failure` a `kill -TERM` — including a `mool daemon stop` from outside — would never be revived, whatever the exit code. `Restart=always` revives the dashboard after any exit; `systemctl --user stop moolmesh` still stops it for good, because systemd never restarts a service it stopped itself.
>
> `Restart=on-failure` remains a valid choice if you only want real failures revived: `mool daemon start`/`mool dashboard` exit 1 when they cannot start (port already in use, another MoolMesh on the port), and a supervised run never silently moves to the next port. But a terminated process will stay down until you start it again.
>
> **Note:** `mool daemon start` auto-detects systemd (`$INVOCATION_ID`) and stays in the foreground, so `Type=simple` works correctly. Outside systemd, it double-forks as usual; `--foreground` forces the same behavior without the environment marker. When managed by systemd, use `systemctl --user stop/restart moolmesh` instead of `mool daemon stop/restart` — MoolMesh warns, but it cannot restart the unit for you.

### Container (Docker)

A small official image is included (`Dockerfile` + `.dockerignore`, base
`python:3.12-slim`, non-root user, `HOME=/data` as a volume, `EXPOSE 5200` as
documentation only). It installs MoolMesh from source with no dependencies and
runs `mool daemon start --host 0.0.0.0 --port 5200` in the foreground; container
detection (`/.dockerenv`, `/run/.containerenv`, `container=`, or
`MOOLMESH_FOREGROUND=1`) makes `docker stop` a clean SIGTERM exit in under a
second. `/health` is `healthy` without local agent folders; set
`MOOLMESH_GITHUB_ONLY=1` (or `[daemon] github_only = true`) to skip local
provider watchers explicitly. Secrets can come from files with the `*_FILE`
convention (`GITHUB_TOKEN_FILE`, `LLM_API_KEY_FILE`, …) and are never logged.
Build, run without publishing ports, persistence and a neutral Compose example
are in [`docs/CONTAINER.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/CONTAINER.md)
(español: [`docs/CONTAINER.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/CONTAINER.es.md)).

---

## Supported Agents

| Provider | Session source | Format |
|----------|---------------|--------|
| **Claude Code** | `~/.claude/projects/` | JSONL per session + subagent logs |
| **Codex (GPT-5)** | `~/.codex/sessions/` + `state_5.sqlite` | Rollout JSONL + SQLite metadata |
| **Qwen CLI** | `~/.qwen/projects/` | JSONL per chat |
| **OpenCode** | `~/.local/share/opencode/opencode.db` | SQLite (session → message → part) |
| **Cursor** | `~/Library/Application Support/Cursor/User/` (macOS) | SQLite (`state.vscdb` key-value: composer bubbles) |
| **Pi** | `~/.pi/agent/sessions/` (`$PI_CODING_AGENT_DIR`) | JSONL session tree per session |
| **Antigravity** (CLI, desktop app / IDE) | `~/.gemini/antigravity-cli/` (`$ANTIGRAVITY_APP_DATA_DIR`) and `~/.gemini/antigravity/` | JSONL transcript per conversation + SQLite session index (read-only) |

Sessions are auto-discovered on startup. No configuration, no API keys, no cloud services.

---

## Git & GitHub Integration

Register a git repository to unlock Project Pulse and Code Timeline:

```bash
cd /path/to/your/repo
mool repo add                            # Registers the current directory
mool repo add --remote acme/widgets      # No clone: issues, PRs and PR stats only
mool repo add --owner acme --dry-run     # Every repo of an org or user, as remote
```

This ingests commit history and starts polling GitHub for issues, PRs, milestones, and Projects v2.

```bash
mool repo list                           # Show registered repos
mool repo remove                         # Unregister current repo
mool repo sync --all                     # Re-ingest full history
mool repo backfill-pr-stats --all-registered --limit 200   # +/-, files, closed issues of older PRs
mool repo backfill-issue-events --all-registered --limit 100   # timeline: closed/reopened/Project status history
```

All `repo` subcommands default to the current directory when no path is given.

**Per-PR stats:** the GitHub poll also stores, for each new or updated PR, its additions, deletions, changed files and the issues it closes (`closingIssuesReferences`, qualified as `owner/repo#n` — a PR can close issues in other repos). One GraphQL call covers up to 25 PRs, at most 50 PRs per poll; if the call fails the sync continues and the PR stays without stats. PRs cached before the upgrade (or past the per-poll cap) are filled with `mool repo backfill-pr-stats [PATH | --all-registered] [--limit N]` — bounded and resumable, it only asks for PRs still missing stats. The dashboard's PR pipeline (`/api/github/prs`) carries `additions`, `deletions`, `changed_files` and `closes`; `/api/github/issues` lists only issues (`is_pull_request = 0`), never PRs.

**MoolMesh as a coordination data source:** beyond the dashboard, MoolMesh keeps a local, read-only coordination dataset in `github.db` and exposes it to external consumers (for example a sentinel running elsewhere) through `mool activity export` (`activity.v1` 1.1) and the read-only MCP tools, under the `coordination.v1` 1.1 contract ([`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md)). Everything that spends extra GitHub quota or disk is **off by default** under `[github]`: an OSS user with the default config asks GitHub for the same or fewer requests than in 1.39.1 (the projects poll stays on the 1.39.1 lite read: repo-linked boards, `Status`, `first: 10`; no owner-level boards, comments, references, timeline or history backfill). Opt in per feature: `board_fields = true` (complete Projects v2 boards with typed fields, owner-level boards, `content_repo` and pruning), `references = true` (references from title/body/comments, comment poll, parent/sub-issue hierarchy and `repo sync --all` backfill) and `status_history = true` (REST timeline, GraphQL Project status history, option-field diffs and the manual `mool repo backfill-issue-events` flow). `remote_commits = true` stays opt-in as well. Costs per option are in [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md).

**Coordination data ([`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md), contract `coordination.v1` 1.1, github.db migrations 9, 10, 11, 12, 13 and 14, additive; **opt-in with `board_fields`, `references` and `status_history`**):** with `[github] board_fields = true`, every Projects v2 card stores all its fields with their types — single select, iteration, date, number and text — with date values kept separately; `projectsV2` and `fieldValues` are paginated, cards removed from a board disappear on the next read (failed or incomplete reads keep the board, and legacy `project_id IS NULL` cards are pruned only after a complete read of every project), and a project can be found by owner (organization or user) and number; Projects v2 owned by a repo owner are discovered with `organization.projectsV2`/`user.projectsV2` even when they are not linked to any repository (attached to the owner's home repo, cards read once per cycle), and each card stores/export its `content_repo`. Projects polling is the largest GraphQL consumer: repo-linked and owner-level project lists are cached for 10 minutes (`REPO_PROJECTS_TTL`/`OWNER_PROJECTS_TTL`; failed lists retry after 60 s), each board's cards are read once per cycle across all linked repos (stored under each linked repo, diff events only from the home copy), unchanged boards are skipped by a batched 1-point `ProjectV2.updatedAt` check (`GitHubClient.get_projects_updated_at`, verified read-only against GitHub: card moves (Status edits) advance it; other field edits are covered by the 30-minute full read) and a full card read runs every 30 minutes (`[github] project_full_refresh_minutes`, 0 disables it), with the poll cadence set by `[github] project_interval_seconds` (default 60). Scenario of 50 repos and 22 boards: ~7,200 points/hour before (cached lists, 55 card pages every 60 s) → ~586–610 points/hour after (migration 14 adds `project_updated_at`); GraphQL `RATE_LIMIT`/`remaining: 0` is detected per token and waited out until the reset. Every failed or incomplete board read increments `read_failures` with its reason and date (`github_projects`, migration 13) while keeping the previous cards; a complete read clears it, and `freshness.boards` reports it without marking the repo incomplete. With `[github] references = true`, issues, PRs and comments are scanned for references **before** the body is truncated to 500 characters: `#n`, `owner/repo#n`, issue/PR URLs, closing keywords (`closes`, `fixes`, `resolves` and their forms), configured external codes (`[github] reference_patterns = ["TKT#\\d+", "ACME-\\d+"]` — nothing hardcoded) and parent/sub-issue links from the API; they live in `github_references` with their type and source (title, body, comment, api). The hierarchy marker drains more than 50 issues across polls even on a `304`, `subIssues` paginates past 100, and issues GitHub does not return (deleted or converted) are marked processed (`not_found`) so they do not consume the cap on every poll. With `[github] status_history = true`, status history lives in `github_issue_events` with previous/new value, actor, date, project and provenance (`source`): closed/reopened from the REST timeline, exact `Status` changes from GraphQL `ProjectV2ItemStatusChangedEvent` when GitHub records them (a failed read stays pending for retry), and poll diffs of `single_select`/`iteration` fields (`source = diff`, poll time, no actor) that capture the option-field changes GitHub no longer writes to the timeline; matching events are deduplicated and diff events are attributed to the card's `content_repo`; `mool repo backfill-issue-events [PATH | --all-registered] [--missing | --all] [--limit N] [--pause SECONDS]` fills older cached issues and PRs resumable, including the GraphQL status history of elements whose REST timeline was already marked (rerun after migration 12): `--missing` (default) asks pending elements with Projects movement first, `--all` re-reads every cached element least-recently-read first, and `--pause` paces API calls; the normal poll reads elements with a Projects poll-diff event before the rest, even on a `304`. It checks the repo before marking 404/410 elements `gone` (`not_found`): an inaccessible repo (HTTP 403/404) leaves everything pending, is reported once and does not fail the run (exit 0), while other check or element failures exit 1; `gone` rows from an access loss are retried when the repo answers again. Dashboard, MCP, mool-ops snapshots and `mool snapshot export` keep their exact shape and bytes; `mool activity export` works read-only even on a `github.db` from before the coordination migrations (coordination fields come out empty, no migration).

**Activity export (`activity.v1` 1.1):** `mool activity export --since YYYY-MM-DD --until YYYY-MM-DD [--repo OWNER/REPO ...] [--reference-sources title,body,comment,api] [--output FILE] [--allow-incomplete]` prints a deterministic JSON document with the issues and PRs active in the range of local days (`[user] timezone`): state, dates, author, labels, milestone, PR stats/closes; the current Projects v2 cards of their boards with every typed field, unique document-wide by `(project_id, item_id)` and with `content_repo` (all cards of the boards, including cross-repo cards — change 1); extracted references (change 2, optionally filtered by origin with `--reference-sources`, default all); and status history (change 3: closed/reopened from the REST timeline, exact GraphQL `ProjectV2ItemStatusChangedEvent` when GitHub records it, and poll diffs of option fields with `source = diff` and poll time; each event carries the additive `event_key` of its canonical fields while `event_id` stays source-specific), per repo with freshness (when a board read failed, `freshness.boards` and a note report its failure count and reason without marking the repo incomplete). Exit codes `0` ok, `1` unknown repo/no data, `2` bad arguments, `3` period not covered by the last sync (override with `--allow-incomplete`). Contract: [`docs/schema/activity.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/activity.v1.md) (español: [`activity.v1.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/activity.v1.es.md)). Read-only over `github.db`, no GitHub API calls; `mool snapshot export`/`snapshot.v1` is unchanged.

**Versioned snapshot export:** `mool snapshot export --repo OWNER/REPO --since YYYY-MM-DD --until YYYY-MM-DD [--format json] [--output FILE]` prints one repo's snapshot for a range of local days (`[user] timezone`): issues opened and closed in the period, totals at the cut, merged PRs with their stats (+/-, files, `closes` as `owner/repo#n`) and a `freshness` field — a stable, documented contract ([`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md), `schema_version` `1.0`) for tools that build on MoolMesh. Two exports of the same range are byte-identical (no generation time in the body); `--output` writes atomically. A range the repo's last GitHub sync does not cover (e.g. one that includes today) is refused with exit 3 unless `--allow-incomplete`, which marks it `freshness.complete = false`. Agents get the same payload from the MCP tool `get_snapshot(repo, since, until, allow_incomplete)`. It reads only `github.db` (no new API calls) and excluded repos answer as unregistered.

**Per-device effort export (opt-in):** `mool device init [--label TEXT]` creates `~/.moolmesh/device.json` (mode 600: a random secret that never leaves the machine, your label, and a hash of the machine id — keep it out of dotfile sync). Then `mool effort export --org ORG --timezone IANA --since YYYY-MM-DD --until YYYY-MM-DD --repo OWNER/NAME [--repo …] | --repos-from FILE [--output FILE]` writes, for the **listed repos only**, one row per `(repo, local day, provider)` with `sessions` and `touches` ([`docs/schema/effort.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md), `kind` `moolmesh.effort`). Without a repo list or without `device.json` it refuses; a `device.json` copied from another machine is refused until `mool device init --reset`. The device id in the file is `HMAC(secret, org)` — a different id per organization. Unlisted repos, `exclude_repos`/`exclude_owners` and folders without a remote add nothing (no row, no count, no total). `day` is the local day in `--timezone` (the organization's zone, not this machine's); `repo_id` is the numeric GitHub id, so a transferred repo keeps its series. The primary measure is days worked (distinct `day`s); `sessions`/`touches` are not additive across repos. The header carries `generated_at`, `data_through` and `stale` (the daemon's own record does not cover the period); re-exporting a period replaces it. Same data and arguments give identical `rows`. Read-only, no GitHub API calls, no author identities. `mool device show [--org ORG]` prints the label, the per-org id and whether the file belongs to this machine (never the secret).

**Board repos (issues-only backlogs):** a repo used only as an issue backlog, with no code, is registered as a board — `mool repo add --board acme/backlog` (no local clone needed; a local clone path also works). In `config.toml` that is `kind = "board"` on its `[[repos]]` entry (default `"code"`, today's behaviour; a hand edit is picked up when the daemon restarts). A board runs no `git fetch` and no commit ingestion, only the GitHub issues sync (the same calls as any repo — no new API calls). The portfolio shows it as `board · N abiertas · M cerradas` instead of "0 entregado" and leaves it out of the merged-PR ranking. Agents read the backlog with the MCP tool `get_board_issues(repo, state, label, assignee, min_age_days, max_age_days, days, limit)`: issues filtered by label, assignee and age, plus the issues opened and closed on a local day of the last `days` days (`[user] timezone`) and the open backlog by label. It works on code repos too.

**Remote-only repos (no local clone):** a code repo you follow only through GitHub is registered with `mool repo add --remote acme/widgets` — no clone and no git history; its issues, PRs and per-PR stats are synced like any code repo (`kind = "remote"` in `config.toml`, keyed `remote:github.com/acme/widgets`; `--all` also backfills every issue/PR now). A board stays distinct: a board is a backlog, a remote repo is code whose merged PRs are the delivery. To follow a whole organization **or personal account**: `mool repo add --owner acme [--include 'widget*' ...] [--dry-run] [--limit N]` lists its repos (paginated, at most `--limit`, default 300; the listing stops early when fewer than 100 API calls are left in the hour) and registers each one as remote; `--dry-run` only lists. The portfolio shows a remote repo with GitHub activity in the window as `sin clon` — never "0 entregado" for lack of commits; its merged PRs count as delivery. **Identity is the numeric GitHub id** (github.db migration 8, additive `repos.github_id`): the daemon checks each registered repo with one `GET /repos/{owner}/{repo}` at most every 6 h (an ETag makes an unchanged repo a 304, which does not count against the rate limit; a repo with no id yet is retried every 10 min), and when GitHub answers with a new `owner/name` for the same id — a transfer or a rename — the existing row and config entry are updated, so the issues/PRs series keeps its history; `repo add --remote`/`--owner` with the new name renames instead of duplicating. `repo remove`, `repo sync` and `get_board_issues` accept `owner/repo` for a clone-less repo.

**REST rate budget:** GitHub's REST polls are conditional where possible. Milestones send `If-None-Match` with the stored ETag, so an unchanged repo answers `304`, spends no quota and skips the upsert (ETags live in memory: the first poll after a restart is a `200` per repo, then `304`s). The issues/PRs poll stops paging as soon as a full page reaches items strictly older than the newest `updated_at` already seen (sorted `updated` desc); the full backfill (`mool repo sync --all`) still reads every page. Cadence is configurable under `[github]` in `~/.moolmesh/config.toml`: `issues_interval_seconds` (default `60`, was `15`), `milestones_interval_seconds` (default `60`) and `min_remaining` (default `0`, never pause). With `min_remaining` set, a REST response whose `X-RateLimit-Remaining` is below the floor pauses the next REST calls until `X-RateLimit-Reset` (+1 s), once per window; GraphQL has its own points quota and is not paused.

### GitHub token

A token is resolved automatically in this order:

1. `gh auth token` (GitHub CLI — recommended)
2. `GITHUB_TOKEN` environment variable
3. `~/.moolmesh/config.toml` → `[github] token = "..."`

For **public repos**, no token is needed — commit history works without GitHub API access.

For **private repos**, a token with `repo` scope is required. The easiest way:

```bash
gh auth login                            # Follow prompts, select repo scope
```

If you don't have the GitHub CLI, set the env var or add it to config:

```toml
# ~/.moolmesh/config.toml
[github]
token = "ghp_xxxxxxxxxxxxxxxxxxxx"
```

Without a valid token, `mool repo add` still works — it ingests local git history, but Project Pulse (issues, PRs, milestones) won't have GitHub data.

**Tokens per owner (opt-in):** in `config.toml`, `[github.tokens]` maps an owner (organization or user) to its own token, e.g. `acme = "file:/run/secrets/acme"` or `globex = "env:GLOBEX_TOKEN"`; each value can be `file:PATH`, `env:VAR` or a literal. The client picks the token by the repo owner for REST and GraphQL calls and falls back to the single global token above for owners without one, so existing configurations keep working. Values are never printed or logged; `mool doctor` lists only the owner names that have a token.

**Secrets by file:** every secret environment variable accepts a `*_FILE` companion (`GITHUB_TOKEN_FILE`, `LLM_API_KEY_FILE`, `OPENAI_API_KEY_FILE`, …, and `<NAME>_FILE` for a tmux `key_env`); `[llm] api_key` and `[github] token` also accept `file:`/`env:`. Values are read at run time and never logged.

**Remote commits (opt-in, off by default):** set `[github] remote_commits = true` to read the default branch's commits for clone-less `remote` repos through `GET /repos/{owner}/{repo}/commits` (needs the Contents read permission on the token). Commits are stored in the existing `git_commits` table, idempotently (`UNIQUE(repo_id, sha)` + `INSERT OR IGNORE`), and cloned repos are never fetched this way, so nothing is duplicated; without the flag or the permission those repos simply have no commits. Details in [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md).

**Projects polling cadence and cost:** `[github] project_interval_seconds` sets how often Projects v2 boards are polled (default `60`); `[github] project_full_refresh_minutes` sets the safety full card read (default `30`, `0` disables it). Each board is read once per cycle across its linked repos; in both the default lite read and `board_fields = true` it is skipped when its batched `updatedAt` did not change (a ~1-point query per cycle for all boards; a failed check reads the board as before) and refreshed on that interval, so with the default config an unchanged board costs ~1 point per cycle and 0 card pages (the lite read keeps the 1.39.1 query whenever it reads); the numbers are in [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md) §1.

**REST quota and no-harvest daemons:** `[github] issues_interval_seconds` (default `60`, was `15`), `[github] milestones_interval_seconds` (default `60`) and `[github] min_remaining` (default `0`, never pause) tune REST polling. Milestones use an ETag (`304` costs no quota), changed issues and comment polls stop paging at already-known items, and `min_remaining` pauses REST until the reset when `x-ratelimit-remaining` falls below it. ETags live in memory per repo (a restart costs one charged `200` per repo, then `304` again; details in the doc). `mool dashboard --no-harvest`, `mool daemon start --no-harvest` (also `mool daemon restart --no-harvest`) or `MOOLMESH_NO_HARVEST=1` / `[daemon] no_harvest = true` serves every screen and API from stored data without watchers or harvesters; `/health` reports `"mode": "no-harvest"`. The per-endpoint account is in [`docs/COORDINATION.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.md) §7.

---

## Workspace (observe the work, not just the sessions)

A session's directory name is not the project it worked on. The **Workspace axis** attributes every file-touch to the project that *owns the file* — recovering the real multi-project (M:N) picture, and making a folder visible even before or without any agent (VISION §6).

**Attribute agent work you've already captured** — a read-only pass over `events.db` that maps each absolute `file_path` to its owning workspace (identity ladder `git-remote → git-root → path-hash`, so it survives rename/move/clone and works even without git):

```bash
mool workspace backfill                  # populate workspace.db (reads events.db read-only)
mool workspace list                      # workspaces with session / file / fs-touch counts
mool workspace session <session_id>      # which workspaces a session touched
mool workspace sessions <workspace_key>  # which sessions touched a workspace
```

**Observe folders directly** — mark a root and MoolMesh watches it for file changes, so a materials-gathering folder, a non-CLI tool (e.g. a design app whose output is only observable by path), or non-software work lights up with **zero agent or git activity**. Strictly **opt-in**: with no roots marked, nothing is observed.

```bash
mool workspace root add ~/Projects/campaign --max-depth 4 --exclude drafts
mool workspace root list                 # marked roots
mool workspace root remove ~/Projects/campaign
mool workspace touches <workspace_key>   # filesystem touches attributed to a workspace
```

The watcher is pure-stdlib: a bounded recursive scan with an mtime cursor (no watch-per-file), sensible default excludes (VCS internals, dependency dirs, build outputs, sync/cache folders), and a `max_depth` bound. All path-touches land in a **separate `workspace.db`** — the `events.db` hot path and SSE stream are never touched. Set `hide_project_names = true` under `[workspace]` in `~/.moolmesh/config.toml` to mask folder names in the visible surface.

**See the portfolio** — roll every path-touch into a **machine-wide portfolio** that is *signal-agnostic*: a workspace lights up whether the activity came from a session, the filesystem, or git. On top of it, a local **`delivery_candidate`** flags likely-delivered work — surfaced as a *candidate with confidence, never as a fact* (quiescence plus a recorded second signal: a session close, a git commit, or a new artifact at the root; no cloud entity, no LLM).

```bash
mool workspace rollup                    # (re)build the portfolio rollup + run the detector
mool workspace portfolio                 # hot workspaces, by signal
mool workspace delivery                  # delivery candidates (with confidence + the 2nd signal)
```

The dashboard adds a read-on-load **`/portfolio`** view over `workspace.db` (the SSE stream is untouched). Agents can read all of this over MCP via the read-only workspace tools (`list_workspaces`, `get_session_workspaces`, `get_workspace_sessions`, `get_workspace_touches`, `get_portfolio`, `get_workspace_activity`, `get_delivery_candidates`).

**Team mark + order by config (v1.26)** — every key is optional and empty by default:

- `[user] emails = ["you@example.com"]` — your commit emails (case-insensitive). A hot project state sustained *only* by commits from other people carries `team_only` and the UI shows the `· equipo` chip; local sessions and filesystem touches always count as yours. Nothing per-person is ever exposed, and with no emails configured nothing is marked.
- `[workspace] project_aliases = { "<old path or key>" = "<canonical path or key>" }` — fold a moved/renamed folder (or a container-internal path like `/app`) into the real project: its history, state and outcome move with it, and no origin row remains. A missing destination only warns.
- `[workspace] reference_containers = ["<path>"]` — the folder and its children go to the "Contenedores / referencia" section (never projects), and their activity no longer makes the parent active. Works even if the folder no longer exists.
- `[workspace] temporary_containers = ["<path>"]` — direct children render in their own visible, collapsed "Temporal" section, keeping their state and history.

**One client across several owners, a shared registry, confidential repos (#95)** — every key is optional and empty by default:

- `[workspace] client_owner_aliases = { "acme-labs" = "acme" }` — map a whole owner (an organization or a personal account) to a client. Every repo of that owner, including one created tomorrow, lands under the client with no per-project override. The client attribution ladder, first match wins: **`client_overrides` (per project) > `client_owner_aliases` (per owner) > `personal_orgs` / `client_orgs` > the rest** (externos / referencia, shared folder). An alias also applies to a gitless parent folder (`_acme-labs`) and counts toward the client in the child-repo majority. An alias outranks `personal_orgs`, so an account that is "yours" on one machine can still be grouped under a client.
- `[workspace] client_registry = "~/shared/clients.toml"` — an optional, **read-only** client registry several machines share so they group the same way (a relative path is relative to `~/.moolmesh`). It is merged under the local values: local wins on a conflicting key, lists are unioned, and it is never copied into `config.toml`. A missing or invalid file logs a warning once and the local config applies alone. Format (every key optional; `personal_orgs` is deliberately per machine and not read from it):

  ```toml
  version = 1
  client_orgs = ["acme", "globex"]
  exclude_owners = ["initech"]
  exclude_repos = ["globex/secret-plans"]

  [client_owner_aliases]
  "acme-labs" = "acme"

  [client_overrides]
  "git_remote:github.com/globex/widget-services" = "acme"
  ```

- `[workspace] exclude_owners = ["initech"]`, `exclude_repos = ["globex/secret-plans"]` — confidential repos that are **never read**: no `git fetch`/`git log`, no GitHub API call (issues, PRs, milestones, projects, identity checks), `repo add` (path, `--board`, `--remote`, `--owner`) refuses them (`--owner` on an excluded owner refuses before listing anything), `repo sync`/`backfill-pr-stats` skip them, and they disappear from the portfolio, the MCP tools (`get_portfolio`, `get_portfolio_grouped`, `get_portfolio_production`, `get_board_issues`, `get_snapshot`, `get_github_projects`, `get_github_references`, `get_github_issue_events`, `get_activity`) and `/api/repos`. Matching is case-insensitive; `exclude_repos` accepts `owner/repo`, `github.com/owner/repo` or a GitHub URL. A repo registered **before** it was excluded keeps its stored data — the daemon just skips it (logged once per repo). To delete that data: `mool repo remove <path | owner/repo>` (config entry and its `github.db` rows). Registering a local clone by path still reads its `origin` URL once to learn the owner, and then stops.

**Per-person breakdown, opt-in (#83)** — the portfolio outcome is contributor-agnostic by default. A team coordinator can turn on a breakdown by GitHub login, read only from what `github.db` already caches (no new GitHub call):

```toml
[team]
per_contributor = true                                  # default false
contributor_aliases = { "alice-acme-old" = "alice-acme" } # optional; several logins → one alias are summed
bot_logins = ["ci-runner-acme"]                         # optional; added to dependabot, *[bot], app/*
```

With it on, `get_portfolio_production` (MCP) and `/api/workspace/portfolio/production` carry `per_contributor: true` and, per project, `contributors` (`{login or alias: merged PRs, closed / open issues, all-time and in the window, and PR lines +/- when the PR stats are cached}`) and `contributors_bots`; the daily/weekly digests add a "Por persona" block; the dashboard's production card shows "vista por persona activa" and the breakdown in each project's tooltip. A merged PR is credited to its author, an issue to its first non-bot assignee (else its author); each item to exactly one person, so the per-person sum is the total minus bots. Bots — and items with no login — count in totals, never as a person. With the option off (or absent) every output is byte-for-byte what it was before. Digests already cached keep their text until regenerated.

**Full history once:** `mool repo sync --all-registered [--all | --days N]` syncs every registered repo in one bounded, resumable pass (one repo's error never stops the rest) and prints a summary. With `--all` it ingests the full git history **and** the full issues/PRs history (the incremental poll is capped at 1000 items per repo), marking each repo `history_complete`; until then the portfolio labels outcome totals `desde <first ingested commit>` instead of "all-time". Registered repos that never lit up locally fold into a collapsed "registrados sin actividad" subgroup per client, and a GitHub remote that was never registered reads "no medido" (distinct from "— sin repo" and from a measured "0 entregado").

---

## Tmux observer

A **Tmux** view (`/tmux`) and the `mool tmux` command watch the tmux sessions of this machine and of remote hosts over SSH. Everything is **read-only** — `list-panes` and `capture-pane` only, never a write to a pane — and remote hosts are read with `BatchMode`, one `ssh` command per host and sweep. The observer is documented in [`docs/TMUX.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.md) (español: [`docs/TMUX.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.es.md)).

The view shows machine → session → window → pane, with:

- a **two-axis status per pane** — **activity** (`trabajando` / `quieto` / `muerto`) and **attention** (`te_necesita` / `para_revisar` / `nada`) combine into the colour (red when it needs you: permission, `(y/n)`, a question for the user — `te necesita: te hizo una pregunta` —, an error at the bottom, dead process or stuck; green when working; amber when finished and waiting for review; grey otherwise), with hysteresis so noisy sweeps do not flicker. **Rule A** decides whether a finished turn turns amber: only if the last instruction was yours (typing was seen in that pane before it was sent); an automatic indication leaves it grey, and an unknown origin counts as yours (conservative). An amber `para_revisar` **expires after 1 h** (`review_expires_minutes`). The optional tmux user option `@mool-role` (`supervisado` always asks for review, `silencioso` never, `auto` follows rule A) is read from the pane, window or session only and never inferred. Each window shows its activity dot, `🔴 n` / `🟡 n` badges, a dot strip in pane order, and a red border only when something needs you; **seen** clears amber immediately (automatically from attached client activity or typing, opening the pane's popover, the **marcar visto** button / `POST /api/tmux/seen`). Windows can be muted with 🔕 (`POST /api/tmux/mute`): muted windows are collapsed, hidden from the live panel and never sent to the LLM;
- **pane categories** — `agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh` or `otro`, deduced from its command, its child process names (base names only, never stored) and its title, and correctable by the LLM until the command or its processes change. Each category has its own shape: the agent is a full card (provider, highlighted phrase, concrete detail, location, session link), monitors and servers are single lines, the running shell is medium, the idle shell is a minimal `tmux_id · shell · location` row, and editor/ssh/other are compact;
- a **short phrase in Spanish per pane** (with its own hint and character cap per category) and a summary per window, generated by configurable OpenAI-compatible LLM servers with failover, per-server `timeout`, `max_concurrent` and `local`, and only for panes whose content changed; idle shells get a programmatic `shell · <location>` phrase and private panes get a metadata-only phrase, without requesting the LLM. A server is local when `local = true` or its URL points to localhost/a private network; everything else is **cloud**, which is **opt-in**: a cloud server receives redacted pane content **outside this machine**, contradicting MoolMesh's zero-cloud default — the service logs an explicit warning at start and the API status marks it `cloud: true`. Without servers the view works with programmatic phrases only. Keys are read at run time from `key_env` (environment variable), or `key_file` + `key_var`; never written to the config;
- **every agent provider mapped** to its MoolMesh session: Claude is exact through its own registry; the rest are mapped as `probable` from provider, folder/project tree and recent activity, with timing to break ties, and left unmapped when still ambiguous. Each mapped agent carries its `confidence` and last-event age;
- **the programmatic signals** — command, state, "cambió hace X" from the normalized screen fingerprint (spinners, clocks, counters and durations are ignored), project, category, location, the mapped agent session with its link — and the age of each phrase; clicking a pane opens its **redacted tail** (and its detail when available) and, for `para_revisar` panes, the **marcar visto** action. Agent detection and permission/working/error patterns come from a **TOML registry**: defaults ship inside the package, and an optional user file `~/.moolmesh/tmux-patterns.toml` is merged on top (a list replaces a default list; a `*_extra` key appends to it; invalid TOML or regex logs a warning and falls back to the defaults). An agent is detected by command name or by child-process arguments (for example `node …/codex`), including `agy`/`antigravity`, so new agents and prompt wordings can be added without touching code;
- a **live panel** fixed on the right with deterministic colour project labels (FNV-1a → 12 tones that avoid the traffic-light colours), **“Ahora”** (active panes, panes changed in the last 60 s and panes where **you are typing** — `tú escribiendo` —; first 6 words of the phrase) and **“Actividad”** (the last **24 h**, configurable with `feed_hours`, merging two-axis transitions with phrase, `escribiendo` and **📨 indicación** events — `recibió indicación (tuya|automática): …`; newest first), fed every 5 s by `/api/tmux/activity`. The panel is **resizable** (drag its left edge, double click to reset) and collapsible; clicking an entry opens the pane's accordions, scrolls to it and highlights it. Filters live in `localStorage` and are applied **server-side** (`hide_cats`, `hide_labels`, `only_label`, `hide_hosts`, `only_host`, `attention`, `kinds`): category chips (monitor de flujo and monitor del sistema off by default), machine chips (click hides or shows, Alt+click or double click shows only that machine, **mostrar todas** resets), project chips grouped by machine with the 4-character machine abbreviation before each group and labels sent as `host/label` (click hides, Alt/double click shows only that one, **mostrar todos** resets), a switch **aplicar también a la vista principal** (off by default; applies only the machine filter there), **solo lo que te necesita o está para revisar** and the indications chip. Each entry shows the machine's 4-character abbreviation before the project. The top counters are **te necesitan / para revisar / trabajando / quietos**, and the tab title counts `(n) Terminales` with a canvas favicon (red / amber / grey);
- **view controls, keyboard and links** — a row below the toolbar picks the **view** (`por máquina`, the default, or the **atención** board: Te necesita / Para revisar / Trabajando / Quietos, oldest first), the **columns** (`auto` or 1–5; `auto`/1/2 on narrow screens) and the **density** (`cómoda`, the default, `compacta` with one line per pane and idle panes folded, or `mínima` with only the dot strip); the three are saved per browser in `localStorage`. A local **search** box (`/`) filters panes, and shortcuts move around: `n`/`p` next/previous red, `a` next amber, `0`–`9` machine, `f` attention only, `v` seen, `Enter` popover, `?` help. `/tmux#pane=<key>` opens a pane's popover directly. Red, amber and working panes show their **time in state** (`rojo hace 12 min`); the live panel folds its filters (`▸ Filtros (n activos)`), adds a **frases** chip, groups repeated transitions and becomes a drawer below 1024 px. There are no browser notifications;
- **custom tab order** — drag the ⠿ handle of a card (or use the keyboard/buttons) to reorder windows within a session; the order is saved on the server with `POST /api/tmux/order` (`tmux_order`), so it is the same in every browser. It is visual only: tmux numbering, pane order inside a card and the live panel do not change;
- **an API for agents** — `GET /api/tmux` takes `?light=rojo|ambar|verde|gris`, `?attention=1` (red and amber, like the MCP tool's `only_attention`) and `?host=<name>`, combined with AND: empty windows, sessions and hosts are pruned, `counts` keeps the global totals and a `filter` field echoes the request. A wrong value, an unknown parameter or host answers `400` with `{"error", "param", "accepted"}`. `GET /api/tmux/schema` serves a JSON Schema of the document (field descriptions and the `state`, `attention`, `light`, `category` and `activity` enums), linked from the document as `schema_url`; `version` stays `1`. Without parameters the document is unchanged apart from `schema_url`;
- the **MCP tool `get_tmux_overview`**, which reads the same snapshot from `tmux.db` read-only (never collects tmux, calls an LLM or includes screen text).

**Privacy.** Before anything is sent to the LLM, secrets are redacted: tokens (`sk-`, `ghp_`, `github_pat_`, `xox?-`, `AKIA`), `Bearer`, JWT, private keys, lines `KEY=` / `TOKEN=` / `SECRET=` / `PASSWORD=` and long hex/base64 strings. A pane whose directory matches the active privacy list sends no content and shows "oculto por privacidad". `[tmux] privacy` chooses that list for the `/tmux` view: `shared` (default) hides the shared `denylist_file`, `own` uses `privacy_terms` plus `privacy_file` (`~/.moolmesh/tmux-privacy-denylist.txt`), and `off` hides nothing; the chosen list decides both what the view hides and what `/tmux` sends to the LLM (pane screen and session messages from `events.db`, still redacted), and a cloud LLM logs a warning when the mode is not `shared`. `[tmux] privacy_match` keeps the default `substring` comparison or chooses `segment` (a term must equal a whole `/`-separated path segment; the configured value is trimmed and lowercased); `mool tmux privacy-check [--json]` reports the active mode and how many panes each term hides, without printing paths or names. Only the MCP `get_tmux_overview` (and the rest of MoolMesh) always applies the shared denylist. `[workspace] hide_project_names` (default `false`) masks project and window names on the visible surface (API, view, live panel and events) and serves hashed window keys (`host:session:#<sha1(name)[:10]>`), resolving them back on writes. The API key never goes in the config: it is read at run time from `key_env`, or from a file (`key_file`) and a variable (`key_var`).

**State.** A new, separate SQLite database — `~/.moolmesh/tmux.db` — holds the current snapshot, history with retention, `tmux_seen` (seen marks, pruned at 2 days), `tmux_muted` (muted windows), `tmux_order` (custom tab order per session), `tmux_feed` (already redacted phrase, `tú escribiendo` and 📨 indication events — never the typed text or the screen) and `tmux_review` (pending `para_revisar` completions, restored across restarts while fresh). `POST /api/tmux/seen`, `POST /api/tmux/mute` and `POST /api/tmux/order` are JSON-only, application/json, same-origin checked, and only write this state in `tmux.db`; they never touch tmux, `events.db`, `workspace.db`, `github.db` or provider data. `events.db`, `workspace.db` and `github.db` are not touched by the observer, and screen text is never stored.

**Off by default.** `[tmux] enabled = true` in `config.toml` turns the observer on inside the daemon/dashboard; pair it with configurable OpenAI-compatible endpoints in `[[tmux.llm_servers]]` (`name`, `url`, `model`, `key_env`, `key_file`, `key_var`, optional `timeout`, `max_concurrent`, `local`). The commands:

```bash
mool tmux status [--json]              # one line per pane, or the /api/tmux JSON document
mool tmux privacy-check [--json]       # per-term hidden-pane counts, never paths or names
mool tmux serve [--host H] [--port P]  # tmux-only server: /tmux, /api/tmux, /api/tmux/schema, /api/tmux/activity, /api/tmux/pane, /health, POST /api/tmux/seen, /api/tmux/mute, /api/tmux/order
mool tmux demo [--stop]                # disposable fake mool-demo session; --stop kills it
```

`mool tmux serve` runs without the daemon's watchers, so you can try the view next to a daemon already running. The tmux-only server listens on localhost (`127.0.0.1`) by default; expose it with `--host 0.0.0.0` only on trusted networks (for example a tailnet). `mool tmux demo` creates a throwaway local tmux session named `mool-demo` with fake scripts (working spinner, permission prompt, finished agent, shell error, system monitor, log server and idle shell — no real agents, network or LLM) for trying `/tmux`, screenshots and onboarding; it does not reproduce anybody's workstation, and `--stop` deletes it.

All configuration is optional:

```toml
[tmux]
enabled = true
hosts = ["ssh-host"]             # ~/.ssh/config aliases
local_interval = 5               # seconds between local sweeps
remote_interval = 15             # seconds between sweeps of each remote host
capture_lines = 300              # capture-pane -J -S -300
max_chars = 6000                 # max characters sent to the LLM per pane (the tail)
agent_max_chars = 3000           # last messages of the pane's agent session, when mapped
max_per_server = 2
history_days = 7
feed_hours = 24                  # live-panel history window
review_expires_minutes = 60      # rule A amber expires after 1 h
denylist_file = "~/.moolmesh/privacy-denylist.txt"
privacy_match = "substring"      # or "segment": whole /-separated path segment
dashboard_url = ""               # base of the agent session link
ssh_options = []
muted = []                       # window keys host:session:window hidden from LLM and live panel

# Local LLM (Ollama; no key needed)
[[tmux.llm_servers]]
name = "ollama"
url = "http://localhost:11434/v1"
model = "qwen2.5:14b"
# timeout = 30
# max_concurrent = 2

# Cloud LLM (opt-in): receives redacted pane content outside this machine.
[[tmux.llm_servers]]
name = "openrouter"
url = "https://openrouter.ai/api/v1"
model = "openai/gpt-4o-mini"
key_env = "OPENROUTER_API_KEY"
timeout = 60
max_concurrent = 4
```

`hide_project_names` lives in the `[workspace]` section of `config.toml`. The pattern registry file `~/.moolmesh/tmux-patterns.toml` is optional; details of merge rules, per-agent patterns and every field are in [`docs/TMUX.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.md).

---

## Configuration & security

MoolMesh reads agent sessions and writes only its own state under `~/.moolmesh/`; it has no accounts, no cloud and no authentication. The dashboard and the standalone tmux server listen on `localhost` by default; for remote access use a reverse proxy on the same origin or a private network (for example a tailnet), never expose them as-is.

**Host check (`421`).** Every request to the dashboard (HTML, JSON, SSE and `POST`) and to `mool tmux serve` checks the `Host` header (port ignored, case-insensitive). It accepts `localhost`, `127.0.0.1`, `::1`, the explicit bind host (not a wildcard such as `0.0.0.0`, `::` or `*`) and this machine's name; any other name gets `421` with `{"ok": false, "error": "Host no permitido"}` (one warning per rejected host in the log). Names that are not local — a tailnet / MagicDNS name, a LAN IP or a reverse-proxy hostname — go in the new `[dashboard] allowed_hosts` in `~/.moolmesh/config.toml` (shared by the dashboard and `mool tmux serve`):

```toml
[dashboard]
allowed_hosts = ["devbox.example.ts.net", "100.64.0.10"]
```

**No CORS.** Responses no longer carry `Access-Control-Allow-Origin` (JSON, SSE and writes alike): the pages are used from their own origin. A page served from another origin can no longer read the API; proxy it under the same origin if needed.

**Writes.** The tmux write endpoints (`/api/tmux/seen`, `/api/tmux/mute`, `/api/tmux/order`) and `/api/generate-reports` require `POST`, `Content-Type: application/json`, a same-origin `Origin` when present and a JSON object body; `/api/generate-reports` used to be `GET` and now answers `405` (`Allow: POST`) to `GET`.

**Diagnostics.** `mool doctor` exits `1` when a check fails (`N passed, M failed`); warnings (no GitHub token, daemon not running, stale MCP servers) do not count and keep exit `0`. Its port check uses the running daemon's recorded endpoint and reports a mismatch when `/health` answers for a different PID than the pidfile.

---

## MCP Server (Inter-Agent API)

MoolMesh exposes a read-only MCP server over stdio, allowing any MCP-compatible agent to query session data.

The MCP server uses [PEP 723](https://peps.python.org/pep-0723/) inline script metadata for its dependencies (the `mcp` package). This keeps MoolMesh itself zero-dependency while allowing the MCP server to run standalone.

### Quick setup

```bash
mool mcp setup                  # Claude Code (global, user scope)
mool mcp setup claude-desktop   # Claude Desktop (macOS/Linux/Windows)
mool mcp setup cursor           # Cursor IDE
mool mcp setup codex            # Codex (OpenAI CLI)
mool mcp setup qwen             # Qwen CLI
mool mcp setup opencode         # OpenCode
mool mcp setup antigravity      # Antigravity (~/.gemini/config/mcp_config.json)
mool mcp setup json             # Print config JSON for any MCP client
```

The command auto-detects your install method (pipx / uv tool / pip / venv), finds the correct Python and server paths, and checks for the `mcp` dependency. If `mcp` is missing it shows the exact command to install it, or use `--install-deps` to install automatically:

```bash
mool mcp setup --install-deps
```

`--install-deps` installs `mcp>=1.2.0,<2` (the bound matters: `mcp` 2.x is incompatible) the way your install method needs:

| Installed with | `--install-deps` runs |
|----------------|-----------------------|
| `pipx install moolmesh` | `pipx inject moolmesh "mcp>=1.2.0,<2"` |
| `uv tool install moolmesh` | `uv pip install --python <tool python> "mcp>=1.2.0,<2"` |
| `pip install moolmesh` (venv or system) | `<python> -m pip install "mcp>=1.2.0,<2"` |

`uv tool` environments ship without pip, so `python -m pip` does not work in them. If `uv` is not on your `PATH`, reinstall with the dependency included instead: `uv tool install --with "mcp>=1.2.0,<2" moolmesh --force`.

Use `--dry-run` to preview without changing anything: for Claude Code it prints the `claude mcp remove` / `claude mcp add` commands it would run (it never runs them), and for the other clients the config it would write.

### Manual configuration

If you prefer to configure manually, point the client at the Python interpreter
of the environment where MoolMesh (and `mcp`) is installed, and run the server as a
module (requires `mcp>=1.2.0,<2` in that environment, e.g. `pipx inject moolmesh "mcp>=1.2.0,<2"`
or `uv pip install --python /path/to/python "mcp>=1.2.0,<2"`):

```json
{
  "mcpServers": {
    "moolmesh": {
      "command": "/path/to/pipx/venvs/moolmesh/bin/python",
      "args": ["-m", "hub.mcp_server"]
    }
  }
}
```

On Windows the interpreter is `...\Scripts\python.exe`. Don't use
`uv run /path/to/hub/mcp_server.py`: it runs the script in an isolated env without
the `hub` package and fails with `No module named 'hub'`.

### Available tools

All tools are read-only.

| Tool | Description |
|------|-------------|
| `get_server_info` | Running vs installed version of this MCP server, plus a `freshness` block — call it if results look inconsistent: a stale server must be restarted |
| **Events & sessions** | |
| `get_recent_events` | Latest N events across all providers (`offset` for paging) |
| `get_active_sessions` | Sessions active in the last N hours (real elapsed time: UTC `now` minus N hours, independent of timestamp text format) |
| `get_sessions` | Sessions with metadata (title, model, branch, cwd), filterable by provider and branch (same real-hours window) |
| `get_session_detail` | One session's metadata, stats and `linked_sessions` |
| `get_session_events` | A session's events, paginated (up to 500 per page), with `text_mode` none / snippet / full; Pi sessions show only the active branch |
| `get_token_usage` | Token consumption by provider |
| `get_tool_stats` | Top tools used by AI agents |
| `search_events` | Full-text search on event summaries (newest first) |
| `search_session_content` | Full-text search on the stored full text of events |
| `get_project_activity` | Complete project summary with stats |
| **Correlation** | |
| `get_branch_sessions` | Sessions correlated with a git branch |
| `get_session_chain` | Sessions linked to a session (predecessors and successors) |
| **Workspace & portfolio** | |
| `list_workspaces` | Known workspaces with session, file and filesystem-touch counts |
| `get_session_workspaces` | Workspaces a session touched |
| `get_workspace_sessions` | Sessions that touched a workspace |
| `get_workspace_touches` | Filesystem touches attributed to a workspace |
| `get_workspace_activity` | Per-day activity of one workspace (session / filesystem / git) |
| `get_portfolio` | Machine-wide portfolio rollup (with `sessions_worked` / `days_worked`) |
| `get_portfolio_grouped` | The portfolio grouped by client → project → materials, with `freshness` |
| `get_portfolio_production` | Production strip per project: days worked, outcome (all-time and in the window), optional per-contributor breakdown, `freshness`; followed GitHub repos with no local sessions appear with `sessions_measurable: false` (change 9) |
| `get_delivery_candidates` | Likely-delivered work, as candidates with confidence |
| **GitHub** | |
| `get_board_issues` | A repo's issues by label, assignee and age, with opened/closed counts per local day |
| `get_snapshot` | The versioned snapshot of `mool snapshot export` ([`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md)) |
| `get_github_projects` | Projects v2 boards and every card's typed fields (`github_projects`, `github_project_item_fields`) plus `content_repo`, filtered by repo/project and paginated |
| `get_github_references` | Extracted references (`github_references`) with source-repo and destination filters and pagination |
| `get_github_issue_events` | Status history (`github_issue_events`) by repo, issue and local-day range, with pagination (`occurred_at` in UTC, `project_id` and `source`) |
| `get_activity` | The `activity.v1` document, the same output as `mool activity export` with the same filters (`since`, `until`, `repo`, `allow_incomplete`, `reference_sources`) |
| **Tmux** | |
| `get_tmux_overview` | Latest tmux observer snapshot from `tmux.db` (lights, categories, phrases and summaries per host/session/window/pane, mapped agent confidence; `only_attention` keeps red/amber); never collects tmux, calls an LLM or includes screen text |

Resources: `hub://schema` (database schema), `hub://projects` (project list with stats).

The server opens SQLite in read-only mode (`?mode=ro`). It runs as a separate process (~15-20 MB RAM), independent from the dashboard.

A server that is older than the installed version says so: `get_server_info` reports
`stale: true`, tools that return an object add a `stale_server` key, and the first
detection is logged once. Each server also records itself in
`~/.moolmesh/run/mcp-<pid>.json` (removed when it exits) so `mool doctor` can list the
ones running old code — that is MoolMesh's own state, not provider data.

---

## Digest Narratives

Code Timeline generates daily and weekly digests for each registered repo. It opens on yesterday's digest (the last complete day); the `Hoy ↻` button switches the date and loads today.

| Level | What | When |
|-------|------|------|
| **L1** | Raw SQL stats (commits, PRs, issues, LOC) | Always available |
| **L2** | Structured template with bullet points | Always available |
| **L3** | LLM-generated narrative paragraph | When an LLM provider is configured |

L3 works with any OpenAI-compatible API. Configure a single endpoint in `~/.moolmesh/config.toml`:

```toml
[llm]
provider = "openrouter"
api_url  = "https://openrouter.ai/api/v1"
model    = "google/gemma-4-31b-it:free"
api_key  = "sk-or-v1-..."
```

For an ordered local provider, use `provider = "qwen_local"` with `[[llm.servers]]` entries. Servers are tried in the order written:

```toml
[llm]
provider = "qwen_local"

[[llm.servers]]
name           = "primary"
url            = "https://llm-a.example.ts.net/v1"
model          = "model-a"
key_file       = "~/.config/llm/keys.env"
key_var        = "MODEL_A_KEY"
timeout        = 120
max_concurrent = 3
local          = true

[[llm.servers]]
name           = "backup"
url            = "https://llm-b.example.ts.net/v1"
model          = "model-b"
key_env        = "MODEL_B_KEY"
timeout        = 120
max_concurrent = 3
local          = true
```

Each server accepts `name`, `url`, `model`, `key_file`, `key_var`, `key_env`, and optional `timeout` (seconds, default 120), `max_concurrent` (default 3) and `local` (boolean). The key is read at request time from `key_env` or `key_file`/`key_var`; never write the key itself in `config.toml`. A `~` in `key_file` expands against the `HOME` of the process that runs MoolMesh: if you run it with a different `HOME` (a test copy, a service user), use an absolute path, or the key is not found and the server answers 401. `qwen_local` only accepts local server URLs (`localhost`, private networks or a tailnet); a non-local URL is rejected with a clear error even if `local = true`. Failover to the next server happens only on a network error/000, HTTP 502, HTTP 503 or a server timeout; any other response (400/401/500, invalid JSON) fails the operation without trying another server. If every server fails, the request fails without falling back to another provider, and the digest falls back to L2. At most `max_concurrent` requests are in flight per server (3 by default). The local client sends `stream = false`, a low temperature and `chat_template_kwargs = {"enable_thinking": false}` (`thinking_kwargs = false` on a server suppresses it). A server may also set `headers = { "X-Name" = "value" }` for fixed, non-secret headers (auth-looking names are dropped with a warning); `session_header` is tmux-only (see `docs/TMUX.md`).

**Prompt content and privacy.** L3 prompts are in Spanish, explicitly prohibit inventing and do not speculate (facts from the prompt data only, no causes, motives or intentions, and no hedging such as `probablemente`, `sugiere`, `posiblemente`, `parece` or `podría deberse`), and name the real PRs and issues with number and title. The weekly prompt receives a short context from the previous week (its cached L3 if it exists, otherwise its L2 figures) and asks what continued and what changed without inventing; unsupported asks such as review speed or week-over-week trends without data are not included. With `[workspace] hide_project_names = true`, every prompt (any provider) masks the repo label with `masked_label` and masks owner/repo occurrences inside branches, paths, titles, authors and the previous-week context. Matching is case-insensitive; token boundaries treat `/`, `-`, `_` and punctuation as separators and Unicode letters/digits as token characters. Known limitation: camelCase concatenations without a separator (such as `acmeWidget` or `WidgetHelper`), and a name with a letter or digit glued on (such as `widget2`), are not masked. With it off, real names go only to `qwen_local` (validated as a local server); any other provider (`ollama` or an external OpenAI-compatible endpoint) gets the same masked prompt as with `hide_project_names` on. A failed L3 keeps an existing L3 when `force=1` is used; if there was no previous L3, the digest stays on L2.

Supported providers: OpenRouter, OpenAI, Together, Groq, Ollama and `qwen_local`. If the LLM is unavailable, digests fall back to L2 automatically.

### Digest backfill

Generate missing L3 narratives for past local days (ending yesterday) with the local `qwen_local` provider:

```bash
mool digest backfill --since 60d              # daily, yesterday backwards
mool digest backfill --since 8w --period weekly
mool digest backfill --since 60d --repo ownerhandle/acme --dry-run
mool digest backfill --since 2026-01-01 --max-concurrent 1
```

`--since` accepts `Nd`, `Nw` or `YYYY-MM-DD` and always ends yesterday (local day); weekly backfill covers only complete Monday-Sunday weeks. Days or weeks without activity are skipped (`skip (sin actividad)`), and anything with an existing L3 is skipped (`skip (L3 existente)`); existing L2 rows are attempted directly without being served from the L2 cache. Each L3 is written as soon as it is obtained, so the command is idempotent and resumable after an interruption. `--dry-run` lists what it would do and estimates time without calling the LLM or writing. `--max-concurrent` caps requests per server for this run (default 1). The command requires `[llm] provider = "qwen_local"` and fails with a clear error otherwise; it never switches provider mid-run. The daemon's own client allows up to 3 requests per server: if the daemon is running, the combined total must stay at or below 3 per server (lower the limits or run the backfill with the daemon stopped).

### Digest export

Export the digests **already saved** in `daily_digests` as Markdown and JSON — never calls the LLM and never generates digests:

```bash
mool digest export --since 30d --dir ./digests
mool digest export --since 2026-04-01 --until 2026-04-20 --period weekly --dir ./digests
mool digest export --since 30d --repo ownerhandle/acme --min-level 2 --dir ./digests
```

Each digest is written to `DIR/<repo-slug>/<period>-<date>.md` and `.json` (schema [`moolmesh.digest.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/digest.v1.schema.json), contract in [`docs/DIGEST-EXPORT.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/DIGEST-EXPORT.md), Spanish: [`docs/DIGEST-EXPORT.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/DIGEST-EXPORT.es.md)). `--since`/`--until` accept `Nd`, `Nw` or `YYYY-MM-DD` (default end: yesterday; weekly covers complete Monday-Sunday weeks); for each period the highest stored level that meets `--min-level` is chosen (default 3: L3 if it exists, otherwise L2, and so on) and lower-only periods are reported as skipped by level. With `hide_project_names`, the repo, the directory slug and owner/repo occurrences inside the narrative (branches, paths, titles, authors) are masked with `masked_label` / `mask_repo_text`, even if the stored digest was generated with real names. Writes are atomic (`.tmp` + `fsync` + `os.replace`), idempotent by content hash (identical content keeps the files and their mtime untouched; a new L3 replaces an old L2 export), new directories are `0700` and files `0600`, and no absolute paths or host data are written. The final report counts written, unchanged and skipped-by-level entries.

---

## Batch Reports

Generate Markdown analysis reports from the command line:

```bash
# Auto report — writes to ~/.moolmesh/reports/
mool report auto

# Full content (no truncation)
mool report auto --complete

# Filter by project or provider
mool report --project myapp --provider claude --output ./exports
```

---

## CLI Reference

```
mool <command> [options]

Commands:
  dashboard              Start the live monitoring dashboard (foreground)
  daemon start           Run the dashboard as a background service (--foreground: stay attached)
  daemon stop            Stop the background service (returns once it has exited)
  daemon status          Show daemon PID, uptime, autostart, log size (exit 1 if a watcher is degraded)
  daemon restart         Restart the background service
  daemon install         Start the daemon at login (launchd / systemd --user / Task Scheduler)
  daemon uninstall       Remove the autostart created by daemon install
  status [--json]        Quick alias for daemon status
  doctor                 Run system diagnostics (freshness, autostart, stale MCP servers; exits 1 if a check fails)
  install                Install mool command globally (~/.local/bin)
  discover [--json]      List all discovered AI agent projects
  backfill               Import session history outside the live window
  digest backfill        Generate missing L3 digests for past days or complete weeks
  digest export          Export saved digests to Markdown and JSON (no LLM calls)
  sessions               List sessions with metadata (--hours, --provider, --branch, --json)
  export SESSION_ID      Export a session transcript (--format markdown|json, --output FILE)
  link SOURCE TARGET     Link two related sessions (--type continues|references|reviews)
  chain SESSION_ID       Show the sessions linked to a session
  detect-links           Detect temporal links between sessions (--auto stores them)
  report [auto]          Generate batch Markdown analysis reports
  repo add [PATH]        Register a git repo (default: current directory; --board, --remote, --owner)
  repo list              List registered repos with commit counts
  repo remove [PATH]     Unregister a repo (default: current directory; owner/repo if no clone)
  repo sync [PATH]       Re-ingest commit history (--all, --all-registered)
  repo backfill-pr-stats Fetch +/-, files and closed issues of cached PRs
  repo backfill-issue-events Fetch timeline/GraphQL status history of cached issues and PRs
  snapshot export        Versioned JSON snapshot of a repo for a range of days
  activity export        Versioned activity JSON: issues, PRs, board fields, links, history
  device init|show       Opt-in device identity for the effort export
  effort export          Per-device effort (listed repos, local days) as JSON
  workspace ...          Workspace axis: backfill, list, session, sessions, touches,
                         rollup, classify, portfolio, delivery, root add|list|remove
  tmux status [--json]   One line per pane, or the /api/tmux JSON document with --json
  tmux privacy-check [--json]
                         Per-term hidden-pane counts, never paths or names
  tmux serve [--host H] [--port P]
                         Standalone tmux-only server: /tmux, /api/tmux, /api/tmux/schema, /api/tmux/activity, /api/tmux/pane, /health, POST /api/tmux/seen, /api/tmux/mute, /api/tmux/order
  tmux demo [--stop]     Create or remove a disposable fake tmux session
  mcp setup [TARGET]     Configure MCP server (claude-code|claude-desktop|cursor|codex|qwen|opencode|antigravity|json)
  query events           Recent events as JSON
  query sessions         Active sessions as JSON
  query tokens           Token usage by provider as JSON
  query tools            Top tools used by agents as JSON
  query search TEXT      Search events by text as JSON
  query project NAME     Project activity summary as JSON
  query chain SESSION_ID Session chain as JSON

Global options:
  --version              Show version and exit

Dashboard / daemon options:
  --port PORT            Server port (default: 5200)
  --host HOST            Server host (default: localhost)
  --project NAME         Filter to project name
  --providers LIST       Comma-separated: claude,codex,qwen,opencode,cursor,pi,antigravity
  --no-harvest           Serve screens and API from stored data only (no watchers or harvesters)
  --log-level LEVEL      dashboard only: DEBUG|INFO|WARNING|ERROR (default: INFO)

Backfill options:
  --provider P           claude|codex|qwen|pi|antigravity|all (default: all file-based providers)
  --since YYYY-MM-DD     Only files modified on/after this local date
  --dry-run              Count what would be processed; write nothing
  --limit N              At most N files with new data per run (re-run continues)
  --reparse codex|opencode  Re-ingest with the current parser (simulates; --yes applies, after a backup)

Digest backfill options:
  --since ND|NW|YYYY-MM-DD  Range ending yesterday (local day); weekly: complete weeks only
  --repo OWNER/REPO         Only that repo (owner/repo, name or path)
  --period daily|weekly     Digest period (default: daily)
  --dry-run                 List what would be generated and estimate time; no LLM calls or writes
  --max-concurrent N        Max concurrent requests per server for this run (default: 1);
                            with the daemon running, the combined total must stay <= 3 per
                            server (lower the limits or run with the daemon stopped)

Digest export options:
  --since ND|NW|YYYY-MM-DD  Range start (local day); 60d, Nw or a date
  --until ND|NW|YYYY-MM-DD  Range end (inclusive); default: yesterday
  --period daily|weekly     Digest period (default: daily); weekly: complete weeks only
  --repo OWNER/REPO         Only that repo (owner/repo, name or path)
  --dir DIR                 Output directory (DIR/<repo-slug>/<period>-<date>.md|json)
  --min-level N             Minimum digest level 1-3 (default: 3); picks the highest stored level

Report options:
  --complete             Full-content mode: no truncation
  --daily                Only day-level reports (auto mode)
  --output DIR           Output directory
  --provider PROVIDER    Filter by provider
```

Every subcommand has its own `--help`.

**Session transcripts:** `mool export SESSION_ID` writes Markdown (default) or
JSON (`--format json`) to stdout or `--output FILE`, with every event of the
session. For Pi sessions, which are trees (`/tree` goes back and branches), it
shows only the branch the user is on; abandoned branches stay in the database
and in every other view. Other providers' sessions are shown in stored order.

### Agent-friendly CLI (`mool query`)

For agents that don't have MCP support, `mool query` exposes the same data as the MCP server via stdout JSON:

```bash
# Get the last 10 events
mool query events -n 10

# Active sessions in the last 2 hours (real elapsed time: UTC now - 2 h)
mool query sessions --hours 2

# Token consumption by provider since a date
mool query tokens --since 2026-06-01

# Top tools used in a project
mool query tools --project moolmesh -n 5

# Search for events mentioning "daemon"
mool query search "daemon" --provider claude

# Full project activity summary
mool query project moolmesh
```

All output is valid JSON — pipe to `jq`, parse with any language, or use from agent subprocess calls. Also: `mool status --json` and `mool discover --json` for machine-parseable output.

**Before the first daemon start** there is no `~/.moolmesh/events.db` yet. `mool query …` and `mool sessions --json` then print a JSON error object on stdout and exit **1** (the same `no_data` exit as `mool snapshot export` and `mool effort export`), without creating the database:

```json
{"error": "no_data", "message": "...", "hint": "mool daemon start"}
```

A database that exists but cannot be read answers the same way with `"error": "db_unreadable"`. Plain `mool sessions` prints the hint on stderr and exits 1. (`mool status --json` keeps exit 0 with `"running": false`: "not running" is a valid status, while a query with no data is not an answer.) The `mcp` SDK is optional: without it `mool query` and `mool sessions` work and print nothing on stderr; only starting the MCP server reports the missing SDK.

### Health endpoint

When the dashboard is running, `GET /health` returns:

```json
{"status": "healthy", "pid": 4242, "version": "1.36.1", "uptime_seconds": 3600, "events_count": 45231, "watchers": {"...": "..."}, "mode": "harvest"}
```

`status` is `degraded` when a running watcher is dead or stalled. `mode` is `harvest` normally and `no-harvest` when the daemon serves stored data only (`--no-harvest`, `MOOLMESH_NO_HARVEST=1` or `[daemon] no_harvest = true`). `GET /api/freshness` returns the same `freshness` block as the MCP tools.

---

## Architecture

```
hub/
  parsers/         JSONL + SQLite parsers for each provider
  adapters/        Normalize provider entries → unified events
  watchers/        File harvesters: discover → offset → parse → store → SSE
  harvesters/      GitHarvester (120s) + GitHubHarvester (15s/60s)
  integrations/    GitHubClient (REST + GraphQL) + LLM clients
  digests/         L1 Stats → L2 Template → L3 LLM narrative
  correlation/     AI ↔ Git links: Co-Author, issue refs, timestamps
  dashboard/       HTTP server + SSE + 4 HTML pages
  cache/           EventStore (events.db) + GitStore (github.db)
  mcp_server.py    MCP stdio server (read-only, PEP 723 inline deps)
  cli.py           CLI entry point
```

### How data flows

1. **Discovery** scans provider directories for session files
2. **Parsers** read JSONL or query SQLite into typed entries
3. **Adapters** normalize to `UnifiedEvent` with common fields
4. **Watchers** poll incrementally, store atomically in SQLite, push to SSE
5. **Dashboard** serves live feed + analytics via HTTP + Server-Sent Events

All state is persisted in SQLite. Crash-safe, exactly-once semantics via transactional offsets.

---

## Persistence

| Database | Path | Contents |
|----------|------|----------|
| `events.db` | `~/.moolmesh/events.db` | AI session events, file offsets, SSE replay buffer |
| `github.db` | `~/.moolmesh/github.db` | Repos, commits, issues, PRs (and their stats), board fields, references, issue status history, milestones, digests |
| `workspace.db` | `~/.moolmesh/workspace.db` | Workspace attribution, filesystem touches, portfolio rollup, days worked |

The databases are created automatically and migrate on startup (versioned
migrations; a migration that rewrites rows backs up first to
`~/.moolmesh/backups/`, newest 5 of each kind kept). Other files under
`~/.moolmesh/`: `config.toml` (configuration), `daemon.log` (rotated to
`daemon.log.1` past 10 MB) and `hub.log` (CLI and MCP servers), `run/` (the MCP
server registry `mool doctor` reads), `reports/` (`mool report auto`) and, only
after `mool device init`, `device.json` (mode 600).

---

## Reliability

- **Zero-gap SSE** — `id:` fields enable browser reconnection with replay from SQLite
- **Transactional offsets** — events and file positions update in a single transaction
- **Git crash safety** — exceptions caught per-repo, 60s timeout on `git fetch`
- **GitHub ETags** — 304 responses don't consume rate limit
- **Digest fallback** — LLM unavailable → L2 template, no repos → L1 stats
- **OpenCode WAL safety** — read-only SQLite with timeout, never blocks OpenCode writes

---

## Relation to mool-ops

[mool-ops](https://github.com/fmicalizzi/mool-ops) is a separate companion package: an operations tracker for a coordinator, with chained snapshots per repo, round reports and a leadership summary, kept in an organization's private data repo. It lives in `fmicalizzi/mool-ops`, which is **private until its first release**, so that link answers 404 unless you have been given access. Installing MoolMesh does not install it, and MoolMesh does not depend on it.

mool-ops reads MoolMesh only through two versioned exports, called as subprocesses, and never its SQLite files. That contract is:

| Export | Command | Schema | Since |
|--------|---------|--------|-------|
| Snapshot | `mool snapshot export` | [`snapshot.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md) ([JSON Schema](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.schema.json)) | v1.31.0; the zone is always named since v1.36.1 |
| Effort | `mool effort export` (after `mool device init`) | [`effort.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md) | v1.36.0 |

A change to either schema bumps its version here first. The design that led to mool-ops is in [`docs/proposals/mool-ops/`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/proposals/mool-ops/README.md) (#84).

---

## Roadmap

MoolMesh started with coding-agent sessions, but the vision is to **observe the work, not just the sessions** — attributing every file-touch to the project that owns it, and eventually seeing a folder directly, before or without an agent (VISION §6).

| Status | Version | Scope |
|--------|---------|-------|
| **Shipped** | v1.6 | Cross-session linking, session metadata, full text export, full-text search, git branch correlation |
| **Shipped** | v1.7 | **Cursor provider (5th)** — Claude, Codex, Qwen, OpenCode, Cursor; universal `mool mcp setup <client>` |
| **Shipped** | v1.8 | Windows daemon, GitHub client hardening (retry/backoff, pagination), MCP pagination & ordering |
| **Shipped** | v1.9 | Observe-base hygiene: honest session lifecycle, `tool_result` classification, timestamp honesty (#16/#17/#18) |
| **Shipped** | v1.10 | **Workspace axis — Phase A:** `path → workspace` resolver, M:N attribution over a separate `workspace.db` (#20) |
| **Shipped** | v1.11 | **Workspace axis — Phase B:** filesystem watcher — observe marked folders directly, no agent/git required; opt-in roots + mtime cursor into `workspace.db` (#21) |
| **Shipped** | v1.12 | **Workspace axis — Phase C:** signal-agnostic portfolio rollup (session + filesystem + git) + `delivery_candidate` (candidate with confidence); read-on-load `/portfolio` dashboard view (#22) |
| **Shipped** | v1.13 | **Portfolio intelligence — Stage 1:** collapse agent-harness folders onto their real project (session-cwd + validated decode) + hierarchical grouping (subdirs/materials nested, config dotfolders de-prioritized); additive `workspace_classification`, grouped `/portfolio` view (#24) |
| **Shipped** | v1.14 | **Portfolio intelligence — Stage 2:** production-over-time — per-project contribution strip (sessions/day by honest ingestion `created_at`), colored by agent, ordered by recency, 4d/week/month toggle; effort = sessions + active days (not duration); image/video deliverable count; inline SVG (zero-dep); leaf-project caret fix (#24) |
| **Shipped** | v1.15 | **Project Intelligence — Unit 1: outcome layer:** merged-PR / closed-issue / open-issue per canonical project in the production view (authoritative delivery from `github.db`, read-only, contributor-agnostic) + explicit `[workspace] filesystem_monitoring` opt-in flag & dashboard indicator (gates only folder monitoring, not the portfolio) (#27) |
| **Shipped** | v1.16 | **Project Intelligence — Unit 2: derived project state:** per canonical project a single state chip — 🟢 activo · 🟡 enfriándose · 🔵 entregado · 🟠 estancado · ⚪ pausado — fusing local activity (session/fs/git over honest clocks, `_parse_ts`) with the GitHub outcome layer; `outcome_measurable` distinguishes gitless (not measurable) from repo-with-0-PRs (measurable); surfaced with its auditable basis, never a bare flag; absorbs the cold-projects view (#25) (#28) |
| **Shipped** | v1.17 | **Project Intelligence — Unit 3: client/org hierarchy:** a third tier client → project → materials over the portfolio; client = git-remote org (case/underscore-insensitive), ladder override → git-org → parent-folder; known owner orgs = client nodes (`client_orgs`, auto-seeded), the owner's own org shown loose (`personal_orgs`), unknown orgs in an externos/referencia drawer, `SHARED-WORKSPACE` as a shared node; effort + outcome + state rolled up to the client (contributor-agnostic); starts invisible until an owner identity is configured; **closes epic #26** (absorbs client attribution #24 Stage 3) (#29) |
| **Shipped** | v1.18 | **Portfolio UX redesign — Part A (layout):** the `/portfolio` view reclaims the wasted horizontal space — production strip fills its column (replaces the left-anchored inline SVG), dense single-line rows (~2–3× more projects/screen), clean names (`github.com/` dropped, 1 line + ellipsis + tooltip), outcome as a first-class tri-state column (merged-PR / real-0 / no-repo-not-measurable), column headers, derived state as a leading scan-anchor dot; presentation-only (resolver/state/outcome #27/#28/#29, SSE and masking untouched), zero new deps (#35) |
| **Shipped** | v1.19 | **Portfolio UX redesign — Part B (charts + KPIs):** an executive-summary space over the list — a KPI tile row (proyectos activos, PR mergeados all-time, entregados, estancados, clientes), a state-distribution bar (status palette + icon + label, never color-alone) plus a recency histogram (`state.age_days`, real clocks, buckets hoy/1–3d/4–7d/8–30d/>30d) in one card, and top-by-activity / top-by-delivery bars (single hue + direct labels); tri-state honesty in the delivery chart (real-0 ≠ not-measurable), palette validated to avoid the failing categorical trio (ΔE 14.2); presentation-only (zero-dep inline SVG; resolver/state/outcome #27/#28/#29, SSE and masking untouched) (#37) |
| **Shipped** | v1.20 | **Live portfolio — scheduled attribution:** the daemon attributes new sessions to workspaces incrementally (`events.id` cursor in `workspace.db`, advanced only after a successful commit) and refreshes rollup/candidates/classification on new attributions or hourly, so `/portfolio` no longer goes stale until a manual `mool workspace backfill`; toggle `[workspace] auto_attribution` (default on, independent of `filesystem_monitoring`); freshness (`last_attribution_at`) exposed in the monitoring API; disk I/O moved outside the store lock, classification written atomically; `events.db` still read-only (#39) |
| **Shipped** | v1.21 | **Codex in the portfolio + event-time dating:** the Codex parser reads the current `custom_tool_call` format (`exec` JS / `apply_patch`, regex-only extraction, `workdir`-resolved, untruncated); a cwd fallback attributes any provider's sessions that touched no file to their working directory (`via='cwd'`, replaced once a file edge appears); session activity is dated by the earliest event (`event_ts`, mixed formats → UTC day) instead of attribution time, with a one-time automatic re-derive of the history; session counts reconciled from edges (fs/git untouched) (#40, #42) |
| **Shipped** | v1.22 | **Portfolio freshness + test isolation:** `/portfolio` shows when it was last updated ("actualizado hace X") and warns when it is stale, failing, turned off or waiting for a daemon restart (dot + text, no names/paths, lightweight 60 s re-fetch); the test suite can no longer open or migrate the real `~/.moolmesh` (home override before import + guard; real-data tests opt-in and read-only); folder watcher stopped cleanly on shutdown (#43, #44) |
| **Shipped** | v1.23 | **Full history ingestion:** a real, resumable `mool backfill` imports all Claude / Codex / Qwen sessions outside the daemon's 12 h live window (idempotent, batched, `--dry-run`/`--since`/`--provider`); the daemon catches up after downtime without flooding SSE; `--reparse codex --yes` re-ingests older Codex sessions with the current parser (backup first, per-session transaction); cloud-only placeholder files are skipped without triggering downloads; an `events.historical` flag keeps imported history out of the live "recent" feed (#45) |
| **Shipped** | v1.24 | **Honest portfolio (audit #36):** each project dated by its own attribution edges (per-edge activity clock) instead of the latest activity of any session that touched it; totals include nested sub-folders/materials like state does; shell-tool commands no longer become folders; install-day OpenCode rows dated by event time; temp/system folders and app bundles move to "unclassified"; automatic one-time re-derive (#56, #57, #58, #61) |
| **Shipped** | v1.25 | **Pi provider + provider template:** MoolMesh observes the Pi coding agent (tree-aware JSONL parser, file attribution, tokens and cost, daemon/backfill/catch-up/CLI/MCP/dashboard); `docs/PROVIDERS.md` + a provider contract test make new providers cheaper; shell commands never stored as file paths; container-internal paths (`/app`…) are "unclassified"; README "Updating" with `--no-cache-dir` (#66, #64, #63) |
| **Shipped** | v1.26 | **Team & order:** "· equipo" mark when only other people's commits keep a project hot (`[user] emails`, nothing per person exposed); registered-but-inactive repos folded and "no medido"; local-config ordering with `project_aliases` (incl. container paths), `reference_containers`, `temporary_containers`; majority-org client rung; `mool repo sync --all-registered --all` with "desde <fecha>" labels while history is partial (#36, #60, #64, #59) |
| **Shipped** | v1.27 | **Antigravity CLI provider (7th)**; OpenCode no longer loses streamed replies (`mool backfill --reparse opencode`); **`mool daemon install`** (launchd / systemd `--user` / Task Scheduler) and a stale-data flag measured from the data, with `daemon.log` rotation (1.27.2) (#74, #75, #78, #76) |
| **Shipped** | v1.28 | **One local day** (`[user] timezone`, DST-aware) for digests, the workspace rollup and the portfolio, plus the delivery of a time window; OpenCode timestamps in UTC; observe robustness: streaming reads, a per-event full-text cap, self-pruning backups, old data stored as history on any path, provider entry ids (1.28.1) (#81, #79, #52, #54, #62, #67) |
| **Shipped** | v1.29 | **Per-PR stats** (+/-, changed files, closed issues as `owner/repo#n`) and `mool repo backfill-pr-stats`; `daemon stop` waits for the process to exit, shutdown under a second (1.29.1) (#80, #96) |
| **Shipped** | v1.30 | **Board repos** (issues-only backlogs, MCP `get_board_issues`), **remote-only repos** (`repo add --remote`, `--owner`) with identity by GitHub id, owner aliases, a shared client registry and excluded repos (#93, #94, #95) |
| **Shipped** | v1.31 | **Versioned snapshot export** (`mool snapshot export`, MCP `get_snapshot`, [`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md)); outage days re-dated; every module logs under `hub.*` and `daemon start` waits out a slow start (1.31.1–1.31.2) (#82, #101, #107, #108, #111) |
| **Shipped** | v1.32 | **Days worked:** the production strip counts a session on every local day it worked a project (#114) |
| **Shipped** | v1.33 | Active branch of tree sessions in `mool export` and the MCP session events; `mool mcp setup antigravity`; `.git` reads never trigger cloud downloads; orphan workspaces pruned; Codex attribution fixes (#67, #77, #52, #46, #47, #48, #49) |
| **Shipped** | v1.34 | Days worked next to touches in the rollup views; Qwen active branch; parallel tool results visible again (1.34.1); an outage catch-up counts on its own day and `mool export` is complete (1.34.2); migrations logged in `hub.log` (1.34.3) (#122, #123, #127, #131, #132, #130, #136) |
| **Shipped** | v1.35 | **Per-contributor breakdown, opt-in** (`[team]`) in the portfolio and digests; **Antigravity desktop app / IDE** read too (#83, #77) |
| **Shipped** | v1.36 | **Device identity and per-device effort export**, opt-in and deny-by-default (`mool device`, `mool effort export`, [`docs/schema/effort.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md)); the snapshot always names its zone (1.36.1) (#140, #146) |
| **Shipped** | v1.37 | **Tmux observer:** read-only local/SSH tmux panes with two-axis statuses (activity + attention), rule A amber (review expires after 1 h) and optional `@mool-role`, question detection, a TOML per-agent pattern registry (`~/.moolmesh/tmux-patterns.toml`), category-shaped cards, per-category Spanish phrases and window summaries from configurable OpenAI-compatible LLM servers (local or opt-in cloud with `key_env`, `timeout`, `max_concurrent`, `local`), exact/probable agent mapping, typing and 📨 indication events, a 24 h live panel with server-side filters, custom tab order (`POST /api/tmux/order`), redacted tails and `mool tmux demo`; [`docs/TMUX.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.md) / [`docs/TMUX.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.es.md) |
| **Shipped** | v1.38 | **`/tmux` UX:** an attention board as an alternative view, columns (auto/1–5) and density (comfortable/compact/minimal) saved per browser, keyboard shortcuts, local search and `#pane=` deep links, time in state for red/amber/working panes, a shorter live panel with a phrases chip and grouped transitions, and the live panel no longer covers the header |
| **Shipped** | v1.39 | **`/api/tmux` for agents:** `?light=`, `?attention=1` and `?host=` filters with clear `400` errors, a JSON Schema at `/api/tmux/schema` (`schema_url`), filtering shared with the MCP tool, and query strings no longer answer 404 in the daemon |
| **Shipped** | v1.40 | **MoolMesh as a coordination data source:** complete Projects v2 boards, references and status history in `github.db`, `mool activity export` (`activity.v1` 1.1) and read-only MCP tools, per-owner tokens, container mode; extra quota and disk are opt-in under `[github]` (off by default, same or fewer requests than 1.39.1); P0 fixes; v1.40.1 skips unchanged boards in the default read (~4× fewer GraphQL points) |
| **Shipped** | v1.41 | **Daily with local models:** a `qwen_local` digest LLM provider (ordered tailnet/local servers, no fallback to another provider), `mool digest backfill` to fill past L3 narratives, Spanish prompts that forbid inventing and speculating, weekly continuity, and prompt masking under `hide_project_names` and for non-local providers |
| **Shipped** | v1.42 | **Digest export:** `mool digest export` writes stored digests (never calls the LLM) as versioned `moolmesh.digest.v1` Markdown + JSON per repo and period, atomic and idempotent, masked under `hide_project_names` |
| **Shipped** | v1.43 | **tmux for the Command Center + Portfolio identity:** pane `role_label`, window summary v2 (bullets, long text, pending/revision, highlights; facts only), `mool tmux privacy-check` and `privacy_match = "segment"`, read-time Portfolio identity fixes |
| **Shipped** | v1.44 | **Cloud LLM servers for tmux:** per-server `headers`, a stable `session_header` per window/pane (salted hash, no names), `thinking_kwargs` (no `chat_template_kwargs` to cloud servers by default), readable 429/403 errors without the key |
| **Next** | — | **mool-ops engine**, a companion package in its own repo (`fmicalizzi/mool-ops`, private until its first release) that reads MoolMesh only through `mool snapshot export` and `mool effort export` (#84); built and validated on real repos, its first release is the owner's call ([Relation to mool-ops](#relation-to-mool-ops)). The container split (#30) was closed as won't-do for now. Org-scale team visibility stays deferred to `v2.x`; core offers only the opt-in `[team]` breakdown. |
| **Future** | v2.x | Workspace Phase D (cross-machine, opt-in); autonomous agents; org-scale observability |

See [ROADMAP.md](https://github.com/fmicalizzi/moolmesh/blob/main/ROADMAP.md) for detailed plans, open questions, and design principles.

---

## Limitations

- **macOS optimal, Linux supported** — macOS uses `kqueue` for instant detection; Linux uses polling (~1s)
- **No authentication** — dashboard binds to localhost. Use a reverse proxy for remote access
- **Single-user design** — not intended for multi-user or server deployment
- **Python 3.11+** — uses `tomllib` from stdlib
- **GitHub Projects v2 only** — classic Projects (v1) not supported
- **Cursor caveats** — Cursor stores no per-message timestamps locally (MoolMesh approximates them from composer metadata) and its on-disk schema is reverse-engineered, so a Cursor update may temporarily reduce ingestion until the parser is adjusted
- **Antigravity caveats** — the CLI (`agy`) and the desktop app / IDE data dir (`~/.gemini/antigravity`) are both read, a conversation present in both is ingested once (from the CLI dir); model, tokens, cost and git branch are not read (the transcript does not carry them reliably), and the on-disk layout is not a documented API and the CLI ships several releases a week, so an update may temporarily reduce ingestion until the parser is adjusted (details in `docs/PROVIDERS.md`)

---

## Development

```bash
# Run all tests
pytest tests/ -v

# Run with coverage
pytest tests/ -v --cov=hub
```

3500 tests. Zero external dependencies. Python stdlib + SQLite.

See [CONTRIBUTING.md](https://github.com/fmicalizzi/moolmesh/blob/main/CONTRIBUTING.md) for guidelines.

---

## License

[MIT](https://github.com/fmicalizzi/moolmesh/blob/main/LICENSE) — Your telemetry is yours.
