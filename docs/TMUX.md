# The tmux observer, explained

Español: [TMUX.es.md](TMUX.es.md)

This document explains what MoolMesh's tmux observer does, with the rules and numbers exactly as they are in the code. It is meant to be read without being a programmer of this code.

## 1. In one sentence

MoolMesh watches the tmux panes of this machine and of remote hosts over SSH, computes a state and a colour (the traffic light) for each pane and, if an LLM server is configured, asks it for a short phrase in Spanish; it stores the current snapshot and a history in `~/.moolmesh/tmux.db`.

What it **does not** do: it never writes to tmux. It only uses two read commands, `list-panes` and `capture-pane`; it does not send keys or create or kill sessions, windows or panes. Raw screen text is not stored on disk either.

Source: `hub/tmux/__init__.py` (package docstring), `hub/tmux/collector.py` (module docstring, `collect_local`, `collect_remote`), `hub/tmux/store.py` (module docstring).

## 2. What is read from tmux and how often

### The pane list: `list-panes`

It runs:

```
tmux list-panes -a -F '<format>'
```

`-a` asks for all panes of all sessions. The format has **17 fields** separated by tabs. In this order:

1. `session_name` — name of the tmux session.
2. `window_index` — number of the window inside the session.
3. `window_name` — name of the window.
4. `window_id` — window identifier, for example `@3`.
5. `pane_id` — pane identifier, for example `%35`.
6. `pane_index` — number of the pane inside the window (the real tmux number; the list order is by this number).
7. `pane_top` — visual row of the pane inside the window (position data only).
8. `pane_left` — visual column of the pane inside the window (position data only).
9. `pane_pid` — process id (PID) of the pane.
10. `pane_current_command` — command running in the pane right now (for example `bash` or `claude`).
11. `pane_current_path` — current folder of the pane.
12. `pane_active` — `1` if the pane is active, `0` otherwise.
13. `pane_dead` — `1` if the pane process ended, `0` otherwise.
14. `window_activity` — time of the last window activity, in seconds since 1/1/1970 (epoch).
15. `pane_width` — pane width in columns.
16. `pane_height` — pane height in rows.
17. `pane_title` — pane title.

The line is split with at most **16 separators**, so the title (which may contain tabs) stays whole as the last field. Lines using the old 15-field format (without `pane_top` or `pane_left`) are also accepted: both positions are set to 0 in that case. A line that does not have 17 or 15 fields, or whose numbers cannot be parsed, is skipped with a warning in the log; the rest keep going.

### Capturing each pane: `capture-pane`

For each listed pane it runs:

```
tmux capture-pane -p -J -e -t <pane_id> -S -<lines>
```

- `-p` prints to standard output (it displays nothing on the tmux screen).
- `-J` joins lines wrapped by the width.
- `-e` keeps colour codes: they are used to recognise the **grey suggestion** Claude Code preloads in its input box (dimmed text, not sent) and discard it.
- `-t` selects the target pane.
- `-S -<lines>` starts `lines` rows back in scrollback; the value comes from `capture_lines` (default **300**). The minus sign means "backwards" from the visible area.

Right after capture, the text is **normalised** (`screen.normalize`):

- in Claude's input line (the one starting with `❯`, even with leading spaces or a `│` border) everything after the dim-text code (`ESC[2m`) is cut: that is the grey suggestion, and it is **never** read or sent. Non-breaking spaces Claude puts after `❯` are removed.
- if the line still had text the person typed but did not send, the line becomes `❯ [texto escrito sin enviar] <texto>`; if nothing was left, only `❯` remains.
- all colour and control codes are then stripped from the rest of the screen.

From here on, "the capture" means this already normalised text (without colours or the grey suggestion).

Source: `hub/tmux/screen.py` (`normalize`).

If `capture-pane` fails for a pane, a warning is logged and that pane keeps empty content; the rest of the sweep continues.

### Each pane's child processes

`pane_current_command` is not enough to know what really runs inside a pane: it is often the interpreter (`bash`, `python`, `node`) that launched another program or a script. To recognise the category and the agent, the collector also looks at the pane's descendant processes:

- **Where they are read from:** locally, after `list-panes`, it runs `ps -eo pid=,ppid=,comm=,args=` (timeout **10 seconds**). Remotely, the same `ps` runs inside the single `ssh` command, after the captures and the `@@MOOL-PROCS@@` marker. Each `ps` line is read as `pid`, `ppid` (parent pid), `comm` and `args`.
- **What is taken from each process:** starting at `pane_pid`, the child tree is walked by `ppid` (direct children first, then theirs, in order) and only the **base name** (`comm` without a path) is kept, with no arguments. Repeated names are kept once. It stops at **20 names**.
- **Interpreters:** if a process is `bash`, `sh`, `zsh`, `python`, `python3` or `node`, the base name of the script it runs is also kept: `args` is split into words (as a shell would), options starting with `-` are skipped, and `-c`, `-m`, `-e` or `--eval` stop the search (there is no script to record). Full arguments are never kept, only the script's base name.
- If `ps` fails or returns nothing, a warning is logged and panes keep no process list; capture goes on as before.
- **What this is not used for:** process names live only in memory during the sweep; they are not stored in `tmux.db` and do not leave through the API. They are used for the category and for agent mapping.

Source: `hub/tmux/collector.py` (`descendant_procs`, `parse_ps`, `_script_basename`, `_local_ps`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`).

### How often

- **Local:** the interval is `local_interval`, default **5.0 seconds**. It runs on its own thread (`tmux-local`).
- **Remote:** each host in `hosts` has its own thread (`tmux-remote-<host>`) and uses `remote_interval`, default **15.0 seconds**.
- On each pass it performs the sweep and then waits for the interval; if a sweep fails it logs the error and the thread continues.

### Remote hosts over SSH

For each remote host it builds **one single `ssh` command per sweep**:

```
ssh -o BatchMode=yes -o ConnectTimeout=5 <ssh_options...> <host> sh -c '<script>'
```

- `BatchMode=yes` prevents SSH from prompting for a password on the keyboard.
- `ConnectTimeout=5` aborts the connection if it does not answer in **5 seconds**.
- Then come the configured `ssh_options`, as they are, before the host.
- The whole `ssh` process has a default maximum time of **20 seconds**.
- The `<script>` is passed to `sh -c` with shell-escaped quotes (`shlex.quote`).

The remote script does this in a single connection:

1. Prepares `PATH` with `/opt/homebrew/bin:/usr/local/bin:$PATH` so `tmux` is found on macOS and Linux.
2. Runs `tmux list-panes -a -F '<format>'`.
3. Prints a `@@MOOL-CAPTURES@@` marker.
4. Lists only pane ids again (`#{pane_id}`) and, for each one, prints `@@MOOL-PANE <id>@@` and runs `tmux capture-pane -p -J -e -t "<id>" -S -<lines>`.
5. Prints the `@@MOOL-PROCS@@` marker and runs `ps -eo pid=,ppid=,comm=,args=`.

On return, output is split on the `@@MOOL-CAPTURES@@` marker: what comes before is the pane list; what comes after is grouped by each `@@MOOL-PANE ...@@` and joined with newlines to build each pane's content.

### What happens if a host does not answer

Each host has a state (`status`) and an optional error text (`error`):

| State | When it happens |
|---|---|
| `ok` | The sweep worked. On a remote host, there is also at least one pane. |
| `sin conexión` | Remote SSH failed: process timeout, system error launching `ssh`, or exit code **255** from `ssh`. The `error` field keeps the first `stderr` line or `timeout` (or the system error text). |
| `sin sesiones` | There is no tmux server or sessions, or no pane was listed. Locally: system error or `list-panes` timeout, or non-zero exit (except "command not found"). Remotely: non-zero exit with `no server running` or `error connecting`, zero exit with either of those texts on `stderr`, or zero parsed panes. |
| `sin tmux` | The `tmux` command is missing: locally `FileNotFoundError` or `stderr` with `command not found`; remotely `stderr` with `tmux: not found` or `command not found`. |

A failing host does not stop the others: each host has its own thread and its state is saved in the database and in the API document. The state and error are shown as a notice in the view.

Source: `hub/tmux/collector.py` (`LIST_FORMAT`, `parse_list_panes`, `parse_ps`, `descendant_procs`, `_script_basename`, `_local_ps`, `capture_args`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`), `hub/tmux/service.py` (`TmuxService.start`, `TmuxService._loop`, `TmuxService.sweep_local`, `TmuxService.sweep_remote`), `hub/tmux/model.py` (`HostStatus`).

## 3. What is stored and what is not

The database is a separate SQLite file (a database in a single file): `~/.moolmesh/tmux.db`. It does not touch `events.db`, `workspace.db` or `github.db`.

### Tables and columns

**`hosts`** — one row per host:

- `host`: host name (this machine's name for the local one, or the SSH alias for remotes).
- `local`: `1` for this machine, `0` for remote.
- `status`: host state (`ok`, `sin conexión`, `sin sesiones`, `sin tmux`).
- `error`: error text from the last sweep (or empty).
- `scanned_at`: when it was scanned, in seconds since 1970 (epoch).

**`panes`** — one row per pane, with the current snapshot:

- `key`: stable id `<host>/<pane_id>`.
- `host`, `session`, `window_index`, `window_name`, `window_id`, `pane_id`, `pane_index`: the pane's location in tmux.
- `pane_top`, `pane_left`: the pane's position inside the window (row and column), position data for a sketch; they do not define order (order is by `pane_index`).
- `pid`: pane process.
- `command`: current command.
- `path`: current folder.
- `title`: pane title.
- `active`, `dead`: active pane and finished pane flags.
- `window_activity`: window activity timestamp.
- `width`, `height`: size in columns and rows.
- `state`: computed state (ESPERA, ACTIVO, QUIETO, ERROR, MUERTO, TRABADO).
- `light`: traffic light colour (`rojo`, `ambar`, `verde`, `gris`).
- `reasons_json`: list of short reasons stored as JSON (text with brackets and quotes; read back as a list).
- `content_hash`: fingerprint (hash) of the screen captured in that sweep.
- `changed_at`: when the screen last changed (epoch).
- `project`: project folder name, or `hidden:<hash>` when names are hidden, or empty if private.
- `location`: readable label of where it stands (section 4), or empty if private.
- `category`: the pane's computed category (section 4), one of `agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh`, `otro`; the LLM may correct it.
- `private`: `1` if the path falls in the privacy list.
- `agent_json`: mapped agent data for that pane (provider, session id, name, status, confidence and last event) as JSON, or null.
- `updated_at`: when this row was saved (sweep epoch).

**`phrases`** — one phrase per pane requested from the LLM:

- `key`: the pane.
- `text`: the phrase in Spanish.
- `light`: the colour proposed by the LLM (may be null).
- `reason`: the reason proposed by the LLM.
- `generated_at`: when it was generated (epoch).
- `server`: name of the LLM server that answered.
- `content_hash`: hash of the screen it was generated from.
- `detail`: the concrete data returned by the LLM (up to 300 characters).
- `error`: last error refreshing the phrase (if any).
- `llm_category`: the category the LLM corrected (one of the nine, or empty if it corrected nothing).
- `llm_category_cmd`: command-and-process signature the correction applied to; if it changes, the correction is discarded.

**`summaries`** — one summary per window:

- `key`: `<host>/<session>/<window_id>`.
- `text`: the summary.
- `generated_at`: when it was generated (epoch).
- `server`: LLM server that answered.
- `error`: error from the last attempt.

**`history`** — compact history of changes:

- `id`: auto-incrementing number.
- `ts`: time of the change (epoch).
- `key`: the pane.
- `state`: state at that moment.
- `light`: colour at that moment.

A row is added to `history` when a pane appears for the first time or when its `state` or `light` changes relative to the previous saved one for that host. No row is saved per sweep when nothing changed.

### Retention and permissions

- Only the history is pruned: `prune(days, now)` deletes rows from `history` whose `ts` is earlier than `now - days * 86400` (86400 seconds per day). `history_days` defaults to **7**. The other tables are not deleted by this prune.
- Pruning is attempted at most once per hour (when **3600 seconds** have passed since the last one), from the thread that refreshes phrases.
- The database file is left with `0600` permissions: only its owner can read or write it. If the permission cannot be changed, a warning is logged.
- When saving a sweep, `hosts` and `panes` are updated, and panes of that host that no longer appear are deleted from `panes`. Phrases and summaries are saved when generated.

### What is never stored

- **Screen text** captured by `capture-pane` has no column in any table and is not stored on disk. When loading views from the database, each pane's content is empty. The tail shown by `/api/tmux/pane` is built in memory from the latest capture and redacted; if the process restarts, it is lost until the next sweep.
- **Child process names** (`descendant_procs`) live only in memory during the sweep; they have no database column and do not leave through the API.
- The LLM API key is not stored in `tmux.db` or `config.toml`: it is read on the fly from `key_file` and `key_var` (section 7).
- Metadata such as the path (`path`), title (`title`), command (`command`), project name (`project`) and category (`category`) is stored; none of it is "screen text".

Source: `hub/tmux/store.py` (`_SCHEMA`, `TmuxStore.__init__`, `save_sweep`, `save_phrase`, `clear_llm_category`, `save_summary`, `load_views`, `prune`), `hub/tmux/model.py` (`PaneRaw`, `Phrase`, `AgentLink`), `hub/tmux/service.py` (`TmuxService._phrases_loop`, `TmuxService.refresh_phrases`, `TmuxService._apply_categories`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/collector.py` (`descendant_procs`).

## 4. A pane's states

The possible states are **ESPERA, ACTIVO, QUIETO, ERROR, MUERTO and TRABADO**. They are evaluated in order and the first matching rule wins:

1. **MUERTO** — tmux says the pane is dead (`pane_dead` = 1). Reason: `proceso terminado`.
2. **ESPERA** — it asks for permission or a question. The last **15 non-empty lines** of the capture are checked and one must match this pattern (a regular expression: a text template):
   `Permission required|Allow once|Allow always|Do you want to|\(y/n\)|\[y/N\]|\[Y/n\]`.
   Reason: `pide permiso`.
3. **ERROR** — only if the pane's current command (trimmed) is a shell from this list: `bash`, `zsh`, `sh`, `fish`, `dash`. The last **6 non-empty lines** are checked and one must match:
   `Traceback \(most recent call last\)|^\s*\w*Error:|^error[:\[]|FAILED|command not found|Segmentation fault`.
   Reason: `error al final`. If the command is not a shell, this rule is not evaluated.
4. **ACTIVO / TRABADO** — the last **15 non-empty lines** are checked and one must match, case-insensitively, `esc (to )?interrupt` (for example "esc to interrupt"). If it matches:
   - if `now - changed_at < 600` seconds (**10 minutes**), the state is **ACTIVO**;
   - if `now - changed_at >= 600` seconds (**10 minutes**), the state is **TRABADO** and the reason is `sin cambios hace N min`, where N is the whole minutes (`(now - changed_at) // 60`).
5. **QUIETO** — it is the default state (idle). It has several cases:
   - If the command is an agent — `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi` — and `now - changed_at < 7200` seconds (**120 minutes**, 2 hours): state QUIETO, amber colour, reason `terminó, espera instrucción`. If 7200 seconds or more have passed, no other rule applies: it stays QUIETO and grey, with no reason.
   - If the command is **not** a shell (and not an agent, because that branch was already taken): if `now - changed_at >= 600` seconds (**10 minutes**) it stays QUIETO, amber colour, reason `sin salida hace N min`; if less time passed, QUIETO, green colour, reason `trabajando`.
   - If the command is a shell and no previous signal appeared: QUIETO, grey colour, no reason.

`now` is the current time and `changed_at` is the moment of the last detected screen change (explained in section 6). If the pane's path is private, the reason `oculto por privacidad` is also added and the project is left empty, without changing the state or the colour.

Source: `hub/tmux/signals.py` (`SignalTracker._evaluate`, `bottom`, `AGENT_COMMANDS`, `SHELLS`, `_WAITING_RE`, `_ACTIVE_RE`, `_ERROR_RE`, `_minutes`), `hub/tmux/model.py` (`STATES`).

### Where each pane stands (location)

Each pane carries a readable label for its current folder (`location`), never the full path:

- `/` → `raíz del sistema`; the home folder → `home`; `/tmp` or something below → `/tmp`.
- On the local machine it walks up from the folder looking for one with `.git` (without going above the home folder or `/`); if found → `proyecto <nombre>`.
- If there is no project: inside the home folder, one or two levels deep → `~/<ruta>`; deeper, or outside the home folder → `carpeta <nombre>`.
- On remote hosts the disk is not touched: only the `/`, home folder (`/home/<usuario>` or `/Users/<usuario>`), `/tmp` and `carpeta <nombre>` rules.
- Names go through `hide_project_names`; a private pane (denylist) has no location.

Source: `hub/tmux/location.py` (`describe`), `hub/tmux/signals.py` (`SignalTracker._evaluate`).

### Pane categories

Each pane gets a programmatic category (no LLM) with `categorize(command, procs, title)`, looking at the command, the child process names and the title. Everything is compared in lowercase and without accents; from each name only the last segment after `/` is taken. They are evaluated in this order and the first matching rule wins:

| Category | How it is detected (in order) | How it looks on the page |
|---|---|---|
| `agente` | Some name is in `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi`, `antigravity`. | Full card: `tmux_id`, provider, highlighted phrase, `detail` up to 3 lines with "ver más" that opens the popover, location and link to the session. If confidence is `probable` it shows the `probable` chip (tooltip: "mapeo por carpeta y actividad"); if there is a last event, "último evento hace X". |
| `monitor_sistema` | Some name is in `htop`, `btop`, `top`, `nvtop`, `glances`, `atop`, `sensors`, `nvidia-smi`. | A single monospaced line: `tmux_id`, colour dot and phrase; no visible detail. |
| `monitor_flujo` | Some name contains `monitor`, `vigia`, `status`, `estado`, `dashboard` or `watch`, or the title contains one of those words. | A single short line: `tmux_id`, dot and phrase, in smaller type. |
| `servidor` | Some name is in `tail`, `journalctl`, `less`, `lnav`, or contains `log`, `serve`, `server` or `daemon`, or is in `uvicorn`, `gunicorn`, `node`; or something contains `http.server` (name, command or title); or there is `npm`, `pnpm` or `yarn` with `dev` or `start` among the names or command words. | One line: `tmux_id`, dot, command and phrase. |
| `editor` | Some name is in `vim`, `nvim`, `nano`, `emacs`, `hx`. | Compact: one line. |
| `ssh` | Some name is in `ssh`, `mosh`. | Compact: one line. |
| `shell_inactiva` | The base command is a shell (`bash`, `zsh`, `sh`, `fish`, `dash`) and all known child processes are shells too (or there are no processes). | Minimal: a small row or chip `tmux_id · shell · <ubicación>`, in dim grey. |
| `shell_ejecutando` | The base command is not empty and did not fall into any previous category (for example, a shell with a non-shell child process or any other command). | Medium: `tmux_id`, command and phrase in one or two lines. |
| `otro` | There was no base command. | Compact: one line. |

All cards are stacked in one column inside the tab card, in pane-index order, and all open the popover on click; a small category label helps read them at a glance.

**LLM correction (`categoria`):** the JSON may carry the corrected category. If it is text and, lowercased and trimmed, matches one of the nine categories, `phrase_for_pane` stores it in `llm_category`; otherwise it stays empty. The service applies it only if it differs from the programmatic one and signs it with `llm_category_cmd`: command with no surrounding spaces and, if there are processes, `|` followed by the sorted, unique process names. That correction is reused while the signature does not change; if the command or processes change, it is discarded and erased from `phrases` (`clear_llm_category`). If the corrected category matches the programmatic one or is invalid, it is not stored as a correction.

Source: `hub/tmux/category.py` (`categorize`, `_fold`, `_base`, `_is_server`, `_AGENTS`, `_SYSTEM_MONITORS`, `_FLOW_WORDS`, `_LOG_COMMANDS`, `_SERVER_WORDS`, `_SERVER_COMMANDS`, `_PACKAGE_RUNNERS`, `_EDITORS`, `_SSH`, `_SHELLS`), `hub/tmux/service.py` (`_category_signature`, `_programmatic_category`, `_apply_categories`, `_resolve_category`, `_clear_stored_category`), `hub/tmux/llm.py` (`_llm_category`, `_validated_phrase`, `phrase_for_pane`), `hub/tmux/store.py` (`clear_llm_category`, `_SCHEMA`), `hub/dashboard/static/tmux.html` (`renderPane` and `pane-cat-*` styles).

## 5. The traffic light, rule by rule

The rules are evaluated in the table order: the first matching row wins. Thresholds are shown in minutes (and in seconds in parentheses).

| Priority | Condition | State | Colour | Reason |
|---|---|---|---|---|
| 1 | `pane_dead` = 1 | MUERTO | rojo | `proceso terminado` |
| 2 | Some of the last 15 non-empty lines matches the waiting pattern | ESPERA | rojo | `pide permiso` |
| 3 | The command is a shell and some of the last 6 non-empty lines matches the error pattern | ERROR | rojo | `error al final` |
| 4 | Some of the last 15 non-empty lines matches the activity pattern and `now - changed_at < 10 min` (600 s) | ACTIVO | verde | `trabajando` |
| 5 | Same as row 4, but `now - changed_at >= 10 min` (600 s) | TRABADO | rojo | `sin cambios hace N min` |
| 6 | The command is an agent and `now - changed_at < 120 min` (7200 s) | QUIETO | ámbar (`ambar`) | `terminó, espera instrucción` |
| 7 | The command is not a shell (nor an agent) and `now - changed_at >= 10 min` (600 s) | QUIETO | ámbar (`ambar`) | `sin salida hace N min` |
| 8 | The command is not a shell (nor an agent) and `now - changed_at < 10 min` (600 s) | QUIETO | verde | `trabajando` |
| 9 | None of the above (includes a shell with no signal and an agent command with 120 min or more) | QUIETO | gris | (no reason) |

The patterns in rows 2, 3 and 4 are those from section 4. Rows 4 and 5 are the same detector according to the threshold; rows 7 and 8 as well. On a private pane the reason `oculto por privacidad` is added, but the chosen row does not change.

### How it combines with the colour proposed by the LLM

The LLM returns a colour in `semaforo`. The function `merge_light(programmatic, llm)` does:

- If the programmatic colour is `rojo`, it always returns `rojo`: programmatic red is never turned off.
- If the LLM proposed one of the four valid colours (`rojo`, `ambar`, `verde`, `gris`), it returns the LLM's (it may raise or lower the level, except for programmatic red).
- If the LLM did not propose a valid colour (or there is no phrase), it returns the programmatic one; if that one is invalid too, `gris`.

The `PaneView.light` property adds one condition: the LLM's colour **only counts for the exact screen it described**. A hash is a fingerprint of the content; it is computed with SHA-1 (a summary of the screen text). The phrase stores in `content_hash` the hash of the screen it was built from. `PaneView.light` uses the LLM's colour only if the phrase exists, its `content_hash` is not empty and matches the current signals' `content_hash` exactly. If the screen changed, the old phrase's colour is ignored and the programmatic one rules until a new phrase arrives.

### Window colour and counters

- In the `/api/tmux` document, each window's colour is the **worst** of its panes' colours. Severity order is: rojo (0), ámbar (`ambar`, 1), verde (2), gris (3); `worst` takes the minimum. If a window had no panes, the result is `gris`.
- The document's `counts` start at zero for the four colours and add one per pane according to its final colour (`PaneView.light`). Keys are `rojo`, `ambar`, `verde` and `gris`. The text output of `mool tmux status` computes the same counters. In the MCP tool with `only_attention=true`, the counters are recalculated only with the remaining red and amber panes.

Source: `hub/tmux/signals.py` (`SignalTracker._evaluate`, `SignalTracker.update`), `hub/tmux/model.py` (`merge_light`, `severity`, `worst`, `PaneView.light`, `api_document`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService.document`), `hub/cli.py` (`cmd_tmux_status`), `hub/mcp_server.py` (`_get_tmux_overview`).

## 6. "Cambió hace X"

On each sweep, `SignalTracker.update` computes a fingerprint (hash) for each pane with **SHA-1** over the whole normalised capture text (`raw.content`: no colours or grey suggestion): the result is a short text that changes if any character of the captured screen changes. That value is stored as `content_hash`.

For each pane (`<host>/<pane_id>`) the last hash and the last change moment (`changed_at`) are remembered:

- **First time the pane is seen** (it was not in the previous sweep, or the process just started): `changed_at` is taken from tmux's `window_activity` (the last activity time of the window); if that value is 0 or missing, `now` is used.
- **The hash changed** relative to the previous sweep: `changed_at = now`.
- **The hash is the same**: the previous `changed_at` is kept.

If a pane disappears in a sweep, it is forgotten: if it appears again, it is treated as the first time. The API exposes `changed_ago_s` as whole seconds from `changed_at` to `now` (never negative; if `changed_at` is 0, it is null). In the view it is shown as "cambió hace X".

**Why a clock or a spinner resets the counter:** the hash is computed over all text captured from the last `capture_lines` lines (default 300), before cleaning borders or redacting (only without colours or the grey suggestion). If the screen has a running clock or a spinning spinner, each sweep captures a different character and the hash changes; therefore `changed_at` is set to `now` again and again. That resets the 10-minute thresholds (TRABADO or "sin salida") and makes the pane ask for a phrase again when its colour interval passes (section 9).

**Window last activity:** in `api_document`, for each window it looks at panes with a non-null `changed_ago_s` and chooses the one with the smallest `changed_ago_s` (the most recent change). It is published as `last_activity`: `{key, command, changed_ago_s, phrase}`, with that pane's phrase. If no pane has `changed_ago_s`, it stays `null`.

Source: `hub/tmux/signals.py` (`SignalTracker.update`), `hub/tmux/model.py` (`_age`, `api_document`), `hub/tmux/service.py` (`TmuxService._apply_sweep`).

## 7. How the text sent to Qwen is built

Before sending a screen to an LLM it is cleaned, redacted (secrets are masked) and cut from the tail. For a private pane no context is built and no request is made.

### Capture, cleaning and character cap

The starting text is the normalised capture (section 2; in memory). The order is:

1. **Clean** (`clean`):
   - removes border characters `│┃┆┊║╎╏▕▏` anywhere;
   - replaces **3 or more spaces in a row** with **2** spaces and trims trailing spaces on each line;
   - drops lines that, ignoring spaces, are made only of ornament characters (`─━═▀▄█■⬝╭╮╰╯┌┐└┘├┤┬┴┼╹╻`) or spaces;
   - merges several consecutive empty lines into one and removes empty lines at the start and end.
2. **Redact** the cleaned text (patterns later in this section).
3. **Cut from the tail**: if `max_chars` is less than or equal to 0, the body is empty; if the text exceeds `max_chars` (default **6000** characters), the last `max_chars` characters are kept (`texto[-max_chars:]`).
4. **Last messages of the agent session** (optional, see below):
   - `last_messages` reads `~/.moolmesh/events.db` in read-only mode. If the file does not exist or `max_chars` (the agent one, `agent_max_chars`, default **3000**) is less than or equal to 0, it returns empty.
   - It looks up that session's events (`WHERE e.session_id = ? ORDER BY e.id DESC`), takes `full_text` if present or `summary` otherwise, skips empty ones, accumulates them until the total reaches `max_chars`, and joins them in chronological order (reversing the list) with newlines. It keeps the last `max_chars` characters.
   - That text is also redacted and gets its own tail cap (`agent_max_chars`; if less than or equal to 0 it becomes empty).
   - If there was agent text, the separator line `--- últimos mensajes de la sesión ---` and the agent block are added.
5. The parts (screen body and, when applicable, separator + agent) are joined with newlines and the complete result is **redacted again**.

### Where the agent's last messages come from

The message block is read from `~/.moolmesh/events.db` for the session mapped to the pane, whatever the agent provider is (not only Claude).

- **Claude:** mapping is exact, through Claude Code's own registry in `~/.claude/sessions/*.json` (only the `.json` files; never the `.key` files next to them). A file is accepted only if it is a JSON object, has a `tmux` text field with a dot, and the part after the last dot is a pane id starting with `%`. `sessionId`, `name` and `status` are taken, and `updatedAt` is used to break ties: if two files point to the same pane, the newer `updatedAt` wins (values that cannot be converted to a number count as 0). It ends up with `exacto` confidence.
- **Other providers:** mapping is **probable**: it looks for a session of the same provider (recognised by the pane's command or its child processes) that worked in the same folder or in the same project tree and has recent activity. If there are several sessions or several panes in the same folder, ties are broken by temporal proximity between the pane's last screen change and each session's events; if it is still ambiguous, that pane is not mapped. It ends up with `probable` confidence.
- This mapping is done on the local sweep; remote panes have no mapped agent (their agent stays null). Agent messages are only read for the local host and when the pane has a mapped agent.

**How it is searched, in detail** (verified by the ORQ against the code):

- Candidates: one single query at a time to `events.db` (read-only), filtering first by date (the last **7 days**) and grouping by provider, session and folder, keeping the newest event of each. Matching against panes is done afterwards, in memory.
- A session serves a pane if it is from the same provider and its folder is the same as the pane's folder, or a folder above or below **inside the same git repository**. If there are several, the one with the newest event wins.
- Tie (two or more panes of the same provider in the same folder): when each pane's screen changed is compared with each session's events; the pair is accepted if they are within **120 seconds** or less and without repeating a session. If it still cannot decide, **that pane is not mapped** (better no session than the wrong one).
- Cache: the "probable" mapping is recomputed at most **every 60 seconds**, or earlier if a pane's command or folder changes. Each session's last event time (Claude included) is updated at most **every 15 seconds**, with a single query for all of them.
- On remote hosts **no session is mapped**, not even Claude: Claude's registry and `events.db` belong to this machine. Remote agents are shown with their category and their phrase, without a session link.

Source: `hub/tmux/agents.py` (`map_other_agents`, `last_event_times`, `_ACTIVITY_WINDOW`, `_CORRELATION_WINDOW`), `hub/tmux/service.py` (`PROBABLE_TTL`, `EVENT_TIMES_TTL`, `_refresh_event_times`).

### Redaction: what is masked

`redact(text)` replaces with the exact text `[REDACTADO]` everything matching these patterns, in this order:

1. **Complete private keys**: blocks starting with `-----BEGIN ... PRIVATE KEY-----` and ending with `-----END ... PRIVATE KEY-----` (or up to the end of the text if there is no closing line).
2. **JWT**: texts starting with `eyJ` with three dot-separated parts (`eyJ....`), as long as they are not attached to another word or hyphen.
3. **Provider tokens**: `sk-` followed by 16 or more letters, digits, `_` or `-`; `ghp_`, `gho_`, `ghu_`, `ghs_` or `ghr_` followed by 20 or more letters or digits; `github_pat_` followed by 20 or more letters, digits or `_`; `xox[abprs]-` followed by 10 or more letters, digits or `-`; `AKIA` followed by 16 uppercase letters or digits.
4. **Bearer**: the word `Bearer` (case-insensitive) with a space and 8 or more non-space characters; `Bearer ` is kept and the rest is masked.
5. **Environment variable lines**: at the start of a line, optional spaces, optional `export`, a variable name containing `KEY`, `TOKEN`, `SECRET`, `PASSWORD` or `PASS` (case-insensitive), an `=` or `:` and a value; the name and separator are kept and the value is masked.
6. **Long strings**: texts of 32 or more characters made of letters, digits, `+`, `/`, `=`, `_` or `-`, provided they have at least one letter and at least one digit. They are not masked if they start with `/`, `.` or `~`.

### Privacy: denylist and `hide_project_names`

- **Denylist**: the file is `denylist_file` (default `~/.moolmesh/privacy-denylist.txt`). It is read line by line: spaces are stripped, empty lines and lines starting with `#` (comment) are ignored. If the file does not exist, the list is empty. A pane is **private** if the current path (`path`) contains, anywhere and case-insensitively, any term from the list (it is a substring comparison, not an exact folder match).
  - If private: `project` stays empty, the reason `oculto por privacidad` is added and `private` is set to 1. On phrase refresh the LLM is not called and no context is built: a **programmatic metadata-only phrase** (`private_phrase`) is stored, with nothing from the screen:
    - the name is `Claude` if the pane is mapped to a Claude session, otherwise the command;
    - if ACTIVO: `<nombre> trabajando hace N min (contenido oculto por privacidad)`;
    - if idle and its last active stretch is known: `<nombre> trabajó N min, quieto hace M min (contenido oculto por privacidad)`;
    - otherwise: `<nombre> quieto hace M min (contenido oculto por privacidad)` (whole minutes, minimum 1; M counts from the last screen change);
    - if it is a mapped local agent session, ` · X mensajes, Y herramientas` is appended: counts of that session in `events.db` (read-only), never text.
  The private pane's location stays empty. `/api/tmux/pane` answers only `{key, private: true}`, with no lines.
  - What the denylist does not change: programmatic state and colour, and the metadata that is stored in `tmux.db` (`path`, `title`, `command`, etc.). It does not keep the pane from appearing in the list either.
- **`hide_project_names`**: it is in the `[workspace]` section of the config (not `[tmux]`) and defaults to `false`. If `true`, the visible project name is masked: `masked_label` returns `hidden:` followed by the first 16 hex characters of a SHA-256 of the name (if the name is not empty). If `false`, the name of the last folder in `path` is shown. A private pane already has an empty project. This only masks the project name; it does not mask `path`, `title`, `command` or screen text.
- **What is never sent to the LLM**: the full raw capture (only the cleaned, redacted, capped tail goes); nothing from a private pane (there is no request); messages from a remote or unmapped agent session (only mapped local sessions are read); the API key; unredacted secrets (all screen and agent text goes through `redact` before leaving). The signal summary attached to the request includes `categoría`, `comando`, `estado`, `luz`, `motivos` and `ubicación`; it does not include `path`, `title` or `project`.
- **The LLM key**: it is read on every call with `read_key(key_file, key_var)`: `.env`-style file (lines `NOMBRE=valor`, `#` comments, optional `export`, single or double quotes around the value, the last occurrence wins). If there is no file or variable, the request goes out without `Authorization`. It is never stored in `config.toml` or `tmux.db`, nor printed in logs or errors.

Source: `hub/tmux/context.py` (`clean`, `build`, `tail_lines`, `AGENT_SECTION`), `hub/tmux/redact.py` (`redact`, `_PRIVATE_KEY_RE`, `_JWT_RE`, `_PROVIDER_KEY_RE`, `_BEARER_RE`, `_ENV_LINE_RE`, `_LONG_TOKEN_RE`, `REDACTED`), `hub/tmux/agents.py` (`load_claude_sessions`, `map_other_agents`, `provider_of`, `last_messages`, `session_counts`), `hub/tmux/signals.py` (`is_private`, `load_denylist`, `SignalTracker._evaluate`), `hub/config.py` (`masked_label`), `hub/tmux/llm.py` (`read_key`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `private_phrase`, `TmuxService._apply_sweep`, `TmuxService.pane_tail`).

## 8. The literal prompt

The prompts and user-message templates below are literal and stay in Spanish: they are the exact text sent to Qwen.

### System prompt for the per-pane phrase

```text
Recibís la pantalla de un pane de tmux. Respondé SOLO un objeto JSON con la forma {"frase": "...", "detalle": "...", "semaforo": "verde|ambar|rojo|gris", "motivo": "...", "categoria": "..."}, sin texto adicional ni bloque de código. La frase y el detalle van en español; respetá el formato y el tope de caracteres de la pista. La frase dice el dato concreto más importante del momento, nunca una frase genérica como "monitorea el sistema". El detalle resume los datos concretos que se ven: números, nombres de tests, último comando. No copies secretos, claves, tokens ni rutas largas. Usá semaforo "rojo" si necesita al usuario (permiso, pregunta o error), "ambar" si terminó y espera instrucción, "verde" si trabaja normalmente y "gris" si está inactivo. El campo opcional "categoria" es tu corrección de la categoría programática si la ves mal; debe ser una de: agente, monitor_sistema, monitor_flujo, servidor, shell_ejecutando, shell_inactiva, editor, ssh, otro; omitilo si está bien. Ejemplos: "CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python", "4 roles: 1 activo, 3 quietos", "claude completó 3 pasos y espera permiso".
```

### System prompt for the window summary

```text
Recibís las frases de los panes de una ventana de tmux. Respondé solo una línea en español, de como máximo 120 caracteres, que resuma qué está pasando en la ventana. No uses JSON, viñetas, comillas ni texto adicional. No inventes datos ni copies secretos o rutas largas.
```

### User message and validation

For the **per-pane phrase**, the user message is:

```text
Categoría: <cat>. Formato: <pista>
Señales: <resumen>

Pantalla del pane:
<contexto>
```

The category (`cat`) is one of the nine from section 4; if an unknown one arrives, `otro` is used. The hint (`KIND_HINTS`) and phrase cap (`CATEGORY_LIMITS`) depend on the category. The hints below are literal (in Spanish, like the rest of the prompt):

| Category | Hint (literal) | Phrase cap |
|---|---|---|
| `agente` | oración de hasta 120 caracteres con la tarea y el último paso; detalle completo | 120 characters |
| `monitor_sistema` | una línea de datos de hasta 80 caracteres, sin verbos, p. ej. CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python | 80 characters |
| `monitor_flujo` | una línea corta de hasta 60 caracteres con el resumen de lo que reporta, p. ej. 4 roles: 1 activo, 3 quietos | 60 characters |
| `servidor` | hasta 80 caracteres: arriba/caído + último evento o error | 80 characters |
| `shell_ejecutando` | hasta 100 caracteres: el comando y su avance o resultado | 100 characters |
| `shell_inactiva` | frase programática shell · ubicación (no la responde el LLM) | 60 characters |
| `editor` | hasta 60 caracteres, compacta | 60 characters |
| `ssh` | hasta 60 caracteres, compacta | 60 characters |
| `otro` | hasta 60 caracteres, compacta | 60 characters |

Idle shells (`shell_inactiva`) make no request to the LLM: their phrase is built in the service as `shell · <ubicación>` (or `shell` if there is no location). `detalle` has no per-category cap: it is cut at **300 characters**.

The `<resumen>` is built exactly like this (comma and space between reasons):

```text
categoría=<category> comando=<command> estado=<state> luz=<light> motivos=<motivos separados por ", "> ubicación=<location>
```

The `<contexto>` is what `context.build` returns (section 7).

Validation of the phrase response:

- Up to **2 attempts** are made (`range(2)`): if the response is not useful, it is requested again.
- The first valid JSON object is sought: starting from every occurrence of `{` with Python's JSON decoder, and the first one that is an object (a `dict`, data with braces) is accepted. If there is none, the attempt is invalid.
- The object must have: `semaforo` equal to one of `rojo`, `ambar`, `verde`, `gris` (before comparing it is lowercased, spaces are trimmed and variants are accepted: `ámbar`, `amarillo`, `amarilla`, `amber`, `yellow` → `ambar`; `grey`/`gray` → `gris`; `red` → `rojo`; `green` → `verde`); and `frase` of text type, non-empty after trimming spaces. If missing or not matching, the attempt is invalid.
- `motivo` is optional (default `""`); if not text, it is converted to text; surrounding spaces are trimmed.
- `detalle` is optional (default `""`): concrete data for the pane detail; it is cut at **300 characters**.
- `categoria` is optional: if text, it is lowercased and trimmed; it is accepted only if it is one of the nine valid categories (otherwise it stays empty). It is the programmatic correction stored in `llm_category` (section 4).
- The phrase is **cut** to its category cap (table above, between 60 and 120 characters); a longer phrase is not rejected, it is truncated.
- **The output is also redacted**: phrase, detail and reason go through `redact()` before being stored, in case the model copied a secret.
- If both 2 attempts fail, it returns an empty phrase with error `respuesta inválida del LLM`. If the client cannot reach any server, it raises `LLMUnavailable` (the scheduler turns it into an empty phrase with the error text).

For the **window summary**, the user message is:

```text
Ventana: <window_name>
- <frase 1>
- <frase 2>
```

The non-empty phrases of the window's panes are used; if there is none, the LLM is not called and error `sin frases de pane` is returned.

Summary validation:

- The response is split into lines, spaces and empty lines are stripped, and lines starting with a code fence (three backticks) are discarded.
- The first line is taken; if it starts with `- ` or `* `, that prefix is removed.
- It is cut to the first **120 characters**.
- If it ends up empty, it returns error `respuesta inválida del LLM` (there is no retry for the summary).
- No JSON is requested for the summary; the request is one line of text.

The LLM client always sends `max_tokens` **200** (the default of `complete`), `temperature` **0.2**, `stream` set to `false` and `chat_template_kwargs: {"enable_thinking": false}`. The endpoint is the server URL with no trailing `/` followed by `/chat/completions`.

Source: `hub/tmux/llm.py` (`SYSTEM_PANE`, `SYSTEM_SUMMARY`, `CATEGORY_LIMITS`, `KIND_HINTS`, `_normal_light`, `_llm_category`, `phrase_for_pane`, `_first_json_object`, `_validated_phrase`, `_one_line`, `summary_for_window`, `QwenClient.complete`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService.refresh_phrases`).

## 9. Pacing of requests to Qwen

### Servers and order (failover)

Servers come from `[[tmux.llm_servers]]`, in config order. Each one has `name`, `url`, `model`, `key_file` and `key_var`. `QwenClient.complete` walks the servers in that order and tries the first one; if it fails, it moves to the next one (failover):

- At most `max_per_server` simultaneous requests per server (default **2**). It is enforced by a per-server slot counter in the client; the scheduler also limits its phrase jobs to `max_per_server × number of servers`.
- For each attempt: it waits for a slot, adds 1 to in-flight requests, records the attempt for the per-minute rate, reads the key at that moment and sends a `POST` to `<url without trailing />/chat/completions` with a maximum time of **120 seconds** (the client default; the service does not change it). If there is a key, it sends `Authorization: Bearer <key>`.
- A failure is: network error, timeout, response with a status other than **200**, invalid JSON, or empty content or content that is not text. It records the server's state (`ok` false and `last_error` with the reason: `timeout`, `error de red`, `HTTP <code>`, `JSON inválido`, `respuesta inválida`) and moves to the next server.
- If none answers, it raises `LLMUnavailable` with the collected reasons (`servidor: motivo; ...`).
- `requests_per_min` counts attempts made in the last **60 seconds** across all servers (not only successful ones). The state the API sees per server is `name`, `ok`, `inflight` (currently in flight) and `last_error`.

### Which panes are requested and how often by colour

The phrase thread runs every **5.0 seconds** (fixed wait between passes). On each pass:

- If there are no LLM servers configured, it does nothing (and generates no summaries either).
- It builds the candidate list with every pane that has signals. For each one it keeps: `key`, the programmatic colour (`sig.light`), its `content_hash`, the last stored phrase (if any) and whether it is a "new red" (`sig.light == rojo` and there is no previous phrase or the previous phrase did not have `light == rojo`).
- `Scheduler.due` decides whether a request is due:
  - if there is no previous phrase: **yes** (always);
  - if the previous phrase's `content_hash` equals the current one: **no** (the same screen is never requested again);
  - if the hash changed: **yes**, only if the minimum interval has passed since `generated_at` of the last phrase, according to the current programmatic colour:

| Current colour | Minimum interval |
|---|---|
| rojo | **20 seconds** |
| ámbar (`ambar`) | **60 seconds** |
| verde | **60 seconds** |
| gris | **300 seconds** (5 minutes) |

- Priority order of the plan: new reds first (priority 0), then any pane that is not grey (priority 1), then greys (priority 2). Within the same priority, the oldest phrase first (smallest `generated_at`; a missing phrase counts as 0 and goes first).
- Before running, the list is filtered: if a pane has a retry recorded for later, it is excluded. How many panes remain in the plan is published as `queue` in the LLM status.
- **When it is not requested again**: when the `content_hash` did not change; when the interval for its colour has not passed yet; when it is waiting for a retry after a recent failure; when it is a private pane (resolved locally with the programmatic privacy phrase from section 7, without building context), or when it is a `shell_inactiva` (resolved locally with `shell · <ubicación>`, also without the LLM).

### How each request runs and what happens on failure

- Each candidate is a job on its own thread. Before running it, the thread sleeps a random time between 0 and **2.0 seconds** (jitter, so they do not all go out together).
- For a non-private pane that is not `shell_inactiva`: if it is local and has a mapped agent, its last messages are read; context (section 7) and the signal summary are built; `phrase_for_pane` is called; the result gets `content_hash` equal to the signals' hash at that moment. The phrase text is cut to its category cap (section 8) and its corrected category is stored as described in section 4.
- Exceptions: if the scheduler catches `LLMUnavailable`, it builds an empty phrase with that error; if it catches any other exception, it logs the error and builds an empty phrase with the exception text. If what it returns is not a phrase, it replaces it with error `respuesta inválida del LLM`.
- With the results:
  - If the phrase comes with `error` and no text, a retry is recorded for that pane starting at `now + 60.0` seconds (`RETRY_AFTER`, fixed in the code). Otherwise that retry is cleared.
  - If the phrase comes with an error and no text but there was a previous phrase, the previous one is **kept** (its text, colour, reason, age, server and hash) and only the new `error` is stored.
  - The phrase is stored in `phrases` and in memory.

### Window summary and its fallback without LLM

After processing phrase results, the "touched" windows (those where a phrase job finished) are updated:

- All current phrases of the panes in that window are gathered (same host, session and window id).
- `_summarize` calls `summary_for_window` with the window name and the non-empty phrase texts. If it returns text, that is the summary and it is stored in `summaries` (key `<host>/<session>/<window_id>`).
- If the LLM is unavailable (`LLMUnavailable`), or there are no pane phrases, or the response is empty, the **fallback without LLM** is used: `fallback_summary` builds the text from the window panes' signals.
  - For each pane it takes its `(state, light)` pair. Each part's text comes from the colour if valid: rojo → `pide permiso`, ámbar → `espera instrucción`, verde → `trabajando`, gris → `inactivo`. If the colour were invalid, it uses the state: ESPERA → `pide permiso`, ACTIVO → `trabajando`, ERROR → `con error`, MUERTO → `muerto`, TRABADO → `trabado`, QUIETO → `inactivo`; if neither, `activo`.
  - It counts how many panes have each label and orders them: first `pide permiso`, `con error`, `trabado`, `muerto`, `espera instrucción`, `trabajando`, `inactivo`; then the rest in alphabetical order.
  - The text is `<N> pane: <count> <label>, ...` (if N is 1 it says `1 pane`, otherwise `N panes`). If there are no panes, `sin panes`.
  - The fallback summary is stored with the current time (`generated_at = now`) and no server.

Source: `hub/tmux/llm.py` (`QwenClient.complete`, `QwenClient.status`, `QwenClient.requests_per_min`, `LLMServer`, `fallback_summary`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.due`, `Scheduler.plan`, `Scheduler.run`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService._resolve_category`, `TmuxService._phrases_loop`).

## 10. Configurable parameters

### The `[tmux]` section of `config.toml`

| Key | Default value | What it does |
|---|---|---|
| `enabled` | `false` | Turns the observer on inside the daemon/dashboard. If `false`, the dashboard does not build the tmux service or expose its routes. It is not required for `mool tmux status` or `mool tmux serve`. |
| `hosts` | `[]` | SSH aliases of remote hosts. Each one runs its sweep with `remote_interval`. |
| `local_interval` | `5.0` | Seconds between local sweeps. |
| `remote_interval` | `15.0` | Seconds between sweeps of each remote host. |
| `capture_lines` | `300` | Lines requested backwards in `capture-pane` (`-S -<lines>`). |
| `max_chars` | `6000` | Character cap of the screen text sent to the LLM (the tail is kept). |
| `agent_max_chars` | `3000` | Character cap of the agent session's last messages (and of its block in the context). |
| `max_per_server` | `2` | Maximum simultaneous requests to each LLM server. |
| `history_days` | `7` | Days the state/colour history is kept. |
| `denylist_file` | `"~/.moolmesh/privacy-denylist.txt"` | File with one privacy term per line. |
| `dashboard_url` | `""` | Base for the agent link in `/api/tmux`: it builds `<base>/?session=<session_id>`. Empty leaves `/?session=<session_id>`. |
| `ssh_options` | `[]` | Extra `ssh` arguments, inserted before the host (for example `["-p", "<port>"]`). |
| `llm_servers` | `[]` | List of LLM servers in `[[tmux.llm_servers]]`, in failover order. Each entry has `name`, `url`, `model`, `key_file` and `key_var` (all text). With no entries there is no LLM. |

Validation: if a value is invalid (wrong type, number less than or equal to 0, etc.) a warning is logged and the default is used. If an `llm_servers` entry is malformed, the whole list becomes empty. Default keys are not written to `config.toml` when they do not change (a config without tmux stays the same).

Outside `[tmux]`: `[workspace] hide_project_names` (default `false`) masks the visible project name (section 7).

### Constants fixed in the code

- **State thresholds** (`SignalTracker.__init__`): `stuck_after = 600` s (**10 min**), `silent_after = 600` s (**10 min**), `idle_agent_after = 7200` s (**120 min**, 2 h).
- **Text windows for detecting signals** (`bottom`): last **15 non-empty lines** for waiting and activity; last **6 non-empty lines** for shell error.
- **Fixed lists**: `SHELLS` = `bash`, `zsh`, `sh`, `fish`, `dash`; `AGENT_COMMANDS` = `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi`.
- **Colours**: severity order `rojo` (0), `ambar` (1), `verde` (2), `gris` (3). The API document uses `version` **1**.
- **Minimum intervals per colour** (`MIN_INTERVAL`): rojo **20** s, ámbar **60** s, verde **60** s, gris **300** s.
- **Scheduler pacing**: retry after error `RETRY_AFTER = 60.0` s; per-job jitter between 0 and **2.0** s; the phrase thread waits **5.0** s between passes; pruning is attempted every **3600** s; `prune` uses **86400** s per day.
- **LLM client** (`QwenClient`): timeout **120** s, `max_tokens` **200**, `temperature` **0.2**, `stream=False`, `chat_template_kwargs={"enable_thinking": False}`, `requests_per_min` window of **60** s, endpoint `/chat/completions`. Up to **2** attempts per phrase in `phrase_for_pane`; summaries do not retry. The summary is cut at **120** characters; the phrase is cut at its category cap (`CATEGORY_LIMITS`: between 60 and 120, see section 8); the detail is cut at **300** characters.
- **Categories and processes**: under each pane up to **20** process names are inspected (`_MAX_PROCS`); interpreters are `bash`, `sh`, `zsh`, `python`, `python3`, `node`; local `ps` has a **10** s timeout. Phrase character limits and the category detection lists are in section 4 and in the section 8 table. The probable agent mapping and its caches are detailed in section 7.
- **Live panel** (`activity.py`): `NOW_ACTIVE_S = 60` s (recent change), `NOW_MAX = 12` entries in "Ahora", `FEED_WINDOW_S = 30 * 60` s (1800 s without `since`), `FEED_MAX = 60` entries in "Actividad", `LABEL_WORDS = 6` words for the label; the page panel polls every **5.0** s.
- **Collector**: local `list-panes` timeout **10** s; each local `capture-pane` timeout **10** s; total `ssh` timeout **20** s; `ConnectTimeout=5` and `BatchMode=yes`; the remote script prefixes `/opt/homebrew/bin:/usr/local/bin` to `PATH` and runs `ps -eo pid=,ppid=,comm=,args=` (marker `@@MOOL-PROCS@@`).
- **Cleaning and redaction**: **3** or more spaces become **2**; the long-string rule starts at **32** characters; `Bearer` requires **8** characters; `sk-` tokens **16**, `gh*_`/`github_pat_` **20**, `xox?-` **10**, `AKIA` **16**; project hash suffix `hidden:` + **16** hex characters; `/api/tmux/pane` tail of **40** lines.
- **Database**: `0600` permissions; history retention defaults to `history_days` (configurable; see table).

Source: `hub/config.py` (`HubConfig`, `_tmux_positive_float`, `_tmux_positive_int`, `_tmux_str_list`, `_tmux_llm_servers`, `masked_label`), `hub/tmux/signals.py` (`SignalTracker.__init__`, `bottom`, `SHELLS`, `AGENT_COMMANDS`), `hub/tmux/model.py` (`LIGHTS`, `merge_light`, `severity`, `worst`, `api_document`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.__init__`, `Scheduler.due`), `hub/tmux/service.py` (`RETRY_AFTER`, `TmuxService.refresh_phrases`, `TmuxService._phrases_loop`), `hub/tmux/llm.py` (`QwenClient.__init__`, `QwenClient.complete`, `phrase_for_pane`, `_validated_phrase`, `_one_line`, `CATEGORY_LIMITS`), `hub/tmux/collector.py` (`collect_local`, `collect_remote`, `remote_script`, `descendant_procs`, `_MAX_PROCS`, `_INTERPRETERS`, `_local_ps`), `hub/tmux/activity.py` (`activity_document`, `NOW_ACTIVE_S`, `NOW_MAX`, `FEED_WINDOW_S`, `FEED_MAX`, `LABEL_WORDS`), `hub/tmux/context.py` (`clean`, `build`), `hub/tmux/redact.py` (`redact`), `hub/tmux/store.py` (`TmuxStore.__init__`, `prune`), `hub/tmux/service.py` (`TmuxService.pane_tail`), `hub/dashboard/static/tmux.html` (`POLL_MS`).

## 11. Where to see it

### The `/tmux` view

The dashboard serves `hub/dashboard/static/tmux.html` at `/tmux` when `[tmux] enabled = true`; if it is not enabled, that route and the API routes answer 404. The page consumes `/api/tmux`, `/api/tmux/pane` and `/api/tmux/activity`. Panes are shown with their category shape (section 4) and there is a fixed right sidebar with the live panel.

### The live panel (the right sidebar)

- **Shape:** fixed vertical bar on the right (`position: fixed`, `right: 0`, `top: 0`, `bottom: 0`), **320 px** wide and full height, with its own internal scroll; the main area leaves the margin on the right. It has a button to collapse it to a **28 px** strip with another button to open it; the collapsed state is stored in `localStorage`. On narrow screens (**less than 900 px**) it becomes a drawer closed by default that opens with the floating **"En vivo"** button.
- **"Ahora" (top):** lists panes in state `ACTIVO` or that changed less than **60 seconds** ago, sorted by `changed_ago_s` ascending, up to **12** entries. Each one shows: `hace X` · colour dot · `host · tmux_id · ventana` · label. The label is the first **6 words** of the phrase (or the command if there is no phrase); on a private pane it is `oculto por privacidad`. JSON fields: `key`, `host`, `tmux_id`, `window`, `light`, `state`, `changed_ago_s`, `label`.
- **"Actividad" (bottom):** lists rows from `history` with `ts > since` (if no `since` is passed, the last **30 minutes**), only for panes that still exist in `views`, newest first, up to **60** entries. Each one shows: `hace X` · colour dot · `host · tmux_id · ventana` · label. Fields: `ts`, `ago_s`, `key`, `host`, `tmux_id`, `window`, `light`, `state`, `label`.
- **"Actividad" labels:** it looks at the new state and the previous row for the same pane in the history: if the new state is `ACTIVO` → `pasó a trabajando`; `ESPERA` → `pide permiso`; `ERROR` → `error al final`; `TRABADO` → `sin cambios hace rato`; `MUERTO` → `proceso terminado`; if the previous one was `ACTIVO` and the new one `QUIETO` → `terminó`; for any other case → `pasó a <state in lowercase>`. On a private pane it is always `oculto por privacidad`. No screen text is stored or shown: only the already redacted phrase (or the command) and these fixed labels.
- **Refresh:** the page requests `GET /api/tmux/activity` every **5.0 seconds**. The first time without `since`; afterwards with `since` equal to the newest `ts` it already has. New entries are added to the in-memory feed without repeating by `ts`+`key` and at most the **60** newest are kept.
- **Clicking an entry:** it looks for the pane card by its `key`. If it does not exist, it does nothing. If it exists, it opens its host and session accordions if they were closed, scrolls the page to the card (`scrollIntoView`) and highlights it for about **2 seconds** with a fading border/halo (`pane-flash` class).

Source: `hub/tmux/activity.py` (`activity_document`, `_view_label`, `_feed_label`, constants `NOW_ACTIVE_S`, `NOW_MAX`, `FEED_WINDOW_S`, `FEED_MAX`, `LABEL_WORDS`, `PRIVATE_LABEL`), `hub/tmux/store.py` (`load_history`), `hub/dashboard/static/tmux.html` (`applySidePanel`, `renderSideEntry`, `mergeActivityFeed`, `pollActivity`, `focusPaneFromActivity`).

### The `/api/tmux` API

`GET /api/tmux` returns the version 1 JSON document with this shape: `version`, `generated_at` (epoch seconds), `counts` (`rojo`, `ambar`, `verde`, `gris`), `llm` (`servers`, `queue`, `requests_per_min`) and `hosts`. Each host has `host`, `local`, `status`, `error`, `scanned_at` and `sessions`; each session has `name` and `windows`; each window has `index`, `name`, `id`, `light`, `summary`, `summary_age_s`, `last_activity` and `panes`. Each pane has `key`, `pane_id`, `index`, `tmux_id`, `top`, `left`, `command`, `category`, `project`, `location`, `detail`, `state`, `light`, `reasons`, `changed_ago_s`, `phrase`, `phrase_age_s`, `phrase_error`, `private` and `agent` (or null; when present, `provider`, `session_id`, `name`, `status`, `confidence`, `last_event_ago_s`, `url`).

- `summary` and `summary_age_s` come from the window's stored summary; if there is no summary, they are empty and null.
- `last_activity` is the pane that changed most recently (see section 6) or null.
- `location` is computed by `hub/tmux/location.py` (section 4), `category` comes from the pane category (section 4) and `detail` is returned by the LLM with the phrase (section 8).
- `agent.confidence` is `exacto` (Claude through its registry) or `probable` (other providers by folder and activity; section 7); `agent.last_event_ago_s` is the number of seconds since that session's last known event, or null if unknown. `agent.url` is built with `dashboard_url` and `/?session=<session_id>`.
- Each pane also carries `tmux_id` (`window.pane`, the real tmux number), `top` and `left` (its position in the window, as position data only). Windows are ordered by index and panes by their tmux index (`pane_index`, 0, 1, 2…), not by their position on screen.
- The API does not include screen text. `/api/tmux/pane?key=<host>/<pane_id>` returns `{"key": ..., "lines": [...]}` with the last **40** cleaned, redacted lines of the in-memory capture; if the pane is private it returns `{"key": ..., "private": true}` without lines; if it does not exist, `{"key": ..., "error": "pane desconocido"}`. The standalone server always answers 200 with JSON; the dashboard one follows its own routes.

### The `/api/tmux/activity` API

`GET /api/tmux/activity?since=<epoch>` returns the activity document (version 1): `version`, `generated_at` (epoch), `now` and `feed`. `since` is optional; if missing or not a valid number, it is ignored (it behaves as if absent and the feed uses the last 30 minutes). `now` and `feed` have the shape and rules of the live panel (above). It includes no screen text.

The route exists in the standalone server and in the dashboard when `[tmux] enabled = true` (otherwise 404, same as `/api/tmux`). It reads the current views with `load_views()` and the history with `load_history()` from the store; to find the previous state of each transition it looks at the previous rows in the history.

### `mool tmux status [--json]`

- If `~/.moolmesh/tmux.db` does not exist, or exists but has neither hosts nor stored views, it performs a single local sweep: `collect_local` with this machine's name, maps Claude sessions and applies the denylist. It does not write to the database, does not query remote hosts and does not call the LLM; phrases stay empty.
- If the database already has data, it reads the stored views and summaries.
- Without `--json`: it prints one line per host whose state is not `ok` (`host: state` and, if present, the error); one line per pane sorted by host, session, window and index with the colour dot (`🔴`, `🟡`, `🟢`, `⚪`), the colour, the state, `host sesión:ventana.pane`, command, `[proyecto]`, the phrase text (or if none, the reasons separated by commas) and the age of the last capture in `s`/`m`/`h`/`d`; at the end, the counters `rojo: N  ambar: N  verde: N  gris: N`.
- With `--json`: it prints the same document as `/api/tmux` with `api_document`, as indented UTF-8 JSON; in `llm` it puts `{}` (the LLM client status is not queried).

### `mool tmux serve [--host H] [--port P]`

Starts a tmux-only HTTP server (without the daemon's other watchers), defaulting to `localhost` and port `5201`. It starts the tmux service and exposes:

- `GET /` → 302 redirect to `/tmux`.
- `GET /tmux` → the static `tmux.html` page.
- `GET /api/tmux` → the JSON document.
- `GET /api/tmux/activity?since=...` → the activity document (`since` is optional; invalid is ignored).
- `GET /api/tmux/pane?key=...` → the redacted tail (or the privacy notice / unknown pane).
- `GET /health` → `{"status": "healthy", "mode": "tmux-only", "version": <installed version>}`.
- Any other route → 404. JSON responses carry `Content-Type: application/json; charset=utf-8` and `Access-Control-Allow-Origin: *`; HTML carries `text/html; charset=utf-8`.

It handles `SIGINT` and `SIGTERM`: it closes the server and stops the service threads.

### The MCP tool

`get_tmux_overview(only_attention: bool = False)` reads the latest snapshot stored in `~/.moolmesh/tmux.db` in read-only mode. It does not run tmux, does not call the LLM and never includes screen text. It returns the `/api/tmux` document (with `llm` empty: servers `[]`, queue 0 and requests per minute 0). Details:

- If the database does not exist, it returns `version` 1, empty `hosts`, zero counters and the note: `tmux observer has no data yet: enable [tmux] in config.toml or run mool tmux serve`.
- If the database is unreadable, it returns `version` 1, empty `hosts`, zero counters and `error: "tmux observer database is unreadable"`.
- With `only_attention=true` it keeps only red and amber panes, removes windows and sessions left empty (hosts are kept) and recalculates counters with the remaining panes.
- If the MCP process is outdated relative to the installed version, the response adds the `stale_server` key.

Source: `hub/dashboard/server.py` (`DashboardServer.__init__`, `DashboardServer._make_handler` and `/tmux`, `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane` routes), `hub/tmux/http.py` (`serve`, `_handler_for`, `activity_payload`, `parse_since`), `hub/cli.py` (`cmd_tmux_status`, `cmd_tmux_serve`, `_tmux_status_needs_sweep`, `_tmux_age`), `hub/tmux/service.py` (`TmuxService.document`, `TmuxService.pane_tail`), `hub/tmux/model.py` (`api_document`), `hub/mcp_server.py` (`_get_tmux_overview`, `get_tmux_overview`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/activity.py` (`activity_document`).
