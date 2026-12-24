# The tmux observer, explained

Español: [TMUX.es.md](TMUX.es.md)

This document explains what MoolMesh's tmux observer does, with the rules and numbers exactly as they are in the code. It is meant to be read without being a programmer of this code.

## 1. In one sentence

MoolMesh watches the tmux panes of this machine and of remote hosts over SSH, computes two axes for each pane —activity and attention— and from them its colour (the two-axis traffic light) and, if an LLM server is configured, asks it for a short phrase in Spanish; it stores the current snapshot and a history in `~/.moolmesh/tmux.db`.

What it **does not** do: it never writes to tmux. It only reads from tmux with `list-panes`, `list-clients` and `capture-pane`; it does not send keys or create or kill sessions, windows or panes. Raw screen text is not stored on disk either. The only writes are MoolMesh's own state in `tmux.db` (seen and mute); the write surface never touches tmux, `events.db` or provider data.

Source: `hub/tmux/__init__.py` (package docstring), `hub/tmux/collector.py` (module docstring, `collect_local`, `collect_remote`), `hub/tmux/store.py` (module docstring).

## 2. What is read from tmux and how often

### The pane list: `list-panes`

It runs:

```
tmux list-panes -a -F '<format>'
```

`-a` asks for all panes of all sessions. The format has **19 fields** separated by tabs. In this order:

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
17. `window_active` — `1` if the pane's window is the active window of its session, `0` otherwise.
18. `session_attached` — number of clients attached to the pane's session.
19. `pane_title` — pane title.

The line is split with at most **18 separators**, so the title (which may contain tabs) stays whole as the last field. Rows using the older **17-field** format (without `window_active` or `session_attached`: they become `False` and `0`) and the old **15-field** format (without `pane_top`, `pane_left`, `window_active` or `session_attached`: positions become 0 and those two become `False`/`0`) are also accepted. A line that does not have 19, 17 or 15 fields, or whose numbers cannot be parsed, is skipped with a warning in the log; the rest keep going.

### The client list: `list-clients`

To know whether someone is watching a session, locally it runs:

```
tmux list-clients -F '#{client_session}	#{client_activity}'
```

Each line carries the session name and that client's last activity time (epoch), separated by a tab. `parse_client_activity` keeps the highest value per session. If the command fails or there are no clients, the result is empty and the sweep continues. That value is kept in memory as the pane's `client_activity` (it has no database column) and is used together with `pane_active`, `window_active` and `session_attached` to mark "seen" automatically (section 5). Remotely it travels inside the single `ssh`, at the end, after the `@@MOOL-CLIENTS@@` marker and with `2>/dev/null || true`.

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

- in Claude, only the **last** line starting with `❯` (even with leading spaces or a `│` border) is the input box; earlier `❯` lines are prompts already sent and are kept as plain text. On that last line everything after the dim-text code (`ESC[2m`) is cut: that is the grey suggestion, and it is **never** read or sent. Non-breaking spaces around `❯` and the text are removed.
- if that line has text the person typed but did not send, `screen.normalize` removes it and leaves only `❯` (it keeps neither the text nor any marker).
- in OpenCode, the input box is the block of `┃` lines directly above the bottom border `╹▀`; the last line of the block is the agent · model status (not input). `screen.typed_text` reads the preceding lines discarding dim or grey runs (the placeholder), and `screen.normalize` replaces each box line by `┃` (without text or marker).
- the real typed text never leaves `hub/tmux/screen.py`: the collector only keeps its **SHA-1 hash** in `input_hash` to detect "you are typing" (section 5); it is neither stored nor shown nor sent to Qwen.
- all colour and control codes are then stripped from the rest of the screen.

From here on, "the capture" means this already normalised text (without colours, the grey suggestion or anything from the input box: neither text nor marker).

Source: `hub/tmux/screen.py` (`normalize`, `typed_text`), `hub/tmux/collector.py` (`_input_hash`).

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
- `light`: legacy column from the LLM traffic light; new phrases store it as null because the LLM no longer proposes a colour (section 5).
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

**`tmux_seen`** — "seen" marks per pane and per completion:

- `pane_key`: the pane (`<host>/<pane_id>`).
- `finished_at`: the completion time of the activity that was marked seen (epoch). The primary key is `(pane_key, finished_at)`: each distinct completion has its own mark.
- `seen_at`: when it was marked seen (epoch).
- `source`: how it was marked: `tmux` (automatic from client activity) or `web` (manual button on the page).

**`tmux_muted`** — windows muted from the page:

- `key`: window key (`<host>:<session>:<window name>`, the same `mute_key` as the API).
- `muted_at`: when it was muted (epoch).

**`tmux_order`** — custom order of the tab cards, per session:

- `scope`: `<host>:<session>`.
- `keys`: JSON list of window keys (`mute_key`) in display order. Windows that do not exist right now keep their place in the list in case they come back. Under `hide_project_names`, the API serves hashed keys (`host:session:#<sha1(name)[:10]>`) and POST requests resolve them to the real key.
- `updated_at`: when it was saved (epoch).

**`tmux_feed`** — content events for the live-panel history:

- `ts`: event time (epoch).
- `pane_key`: the pane (`<host>/<pane_id>`).
- `kind`: `frase`, `escribiendo` or `indicacion`.
- `text`: for `frase`, the already redacted phrase (never the screen); for `escribiendo`, the fixed fact `tú escribiendo`; for `indicacion`, `📨 recibió indicación (tuya|automática): <first 80 redacted characters>` (prefix only on private panes or in the no-text fallback).
- `window_key`: real window key (`host:session:window`) at event time.
- `category`: pane category at event time.
- `tmux_id`: `window.pane` at event time.
- Index `idx_tmux_feed_ts` on `ts` for time ordering and paging.

`tmux_feed` stores the already redacted content of a phrase, the fact that someone is typing or a received indication (`save_indication_event`), **never** the text typed in the box or the screen; it respects the denylist (a private pane contributes its metadata phrase and indications carry no text) and `hide_project_names`. Indications for the same pane within 10 s collapse into a single row. The new tables are MoolMesh's own state: they live only in `tmux.db`. They are not screen text, they are never touched from tmux and have nothing to do with `events.db`, `workspace.db` or `github.db`. Nor are `tmux_seen`, `tmux_muted`, `tmux_order` or `tmux_feed` modified when reading provider data.

### Retention and permissions

- `prune(days, now)` deletes rows from `history` and `tmux_feed` whose `ts` is earlier than `now - days * 86400` (86400 seconds per day). `history_days` defaults to **7** and `feed_hours` is capped at `history_days * 24`. In the same call, `prune_seen(now)` deletes rows from `tmux_seen` whose `seen_at` is earlier than `now - 2 * 86400` (two days). `tmux_muted` and `tmux_order` are never pruned: a muted window stays muted until it is reactivated or its row is removed, and a saved order keeps keys of absent windows.
- Pruning is attempted at most once per hour (when **3600 seconds** have passed since the last one), from the thread that refreshes phrases.
- The database file is left with `0600` permissions: only its owner can read or write it. If the permission cannot be changed, a warning is logged.
- When saving a sweep, `hosts` and `panes` are updated, and panes of that host that no longer appear are deleted from `panes`. Phrases and summaries are saved when generated; seen and mute marks are saved when they happen (automatically or manually).

### What is never stored

- **Screen text** captured by `capture-pane` has no column in any table and is not stored on disk. When loading views from the database, each pane's content is empty. The tail shown by `/api/tmux/pane` is built in memory from the latest capture and redacted; if the process restarts, it is lost until the next sweep.
- **Text typed in the input box** never leaves `screen.py`: the collector keeps only its SHA-1 hash in `input_hash` (in memory) for typing detection; `screen.normalize` removes the box text (leaving only `❯` or `┃`, no marker). It is not stored in `tmux_feed` or any other table, does not leave through the API and does not go to Qwen; `tmux_feed` stores only the already redacted phrase, the fixed fact `tú escribiendo` or an indication event.
- **Child process names** (`descendant_procs`) live only in memory during the sweep; they have no database column and do not leave through the API.
- The LLM API key is not stored in `tmux.db` or `config.toml`: it is read on the fly from `key_file` and `key_var` (section 7).
- Metadata such as the path (`path`), title (`title`), command (`command`), project name (`project`) and category (`category`) is stored; none of it is "screen text".

Source: `hub/tmux/store.py` (`_SCHEMA`, `TmuxStore.__init__`, `save_sweep`, `save_phrase`, `clear_llm_category`, `save_summary`, `load_views`, `mark_seen`, `load_seen`, `prune_seen`, `set_muted`, `load_muted`, `add_feed_event`, `save_indication_event`, `load_feed`, `load_feed_phrase_times`, `prune`), `hub/tmux/model.py` (`PaneRaw`, `Phrase`, `AgentLink`), `hub/tmux/service.py` (`TmuxService._phrases_loop`, `TmuxService.refresh_phrases`, `TmuxService._apply_categories`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/collector.py` (`descendant_procs`).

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

The Model B traffic light has **two independent axes** per pane: **activity** (`trabajando`, `quieto`, `muerto`) and **attention** (`te_necesita`, `para_revisar`, `nada`). The visible colour combines both; red attention wins over any activity. The LLM no longer proposes a colour: it only supplies the phrase, detail and category correction, while attention and activity with hysteresis determine the colour.

**Activity.** Signals are evaluated in this authority order:

1. **Dead:** if `pane_dead` = 1, activity is `muerto` and the pane is not working.
2. **Exact Claude idle:** if the pane is mapped to Claude with `exacto` confidence and Claude's session status is `idle`, it is not working (activity `quieto`, unless dead).
3. **Exact Claude busy:** if Claude's session status is `busy` or `shell`, it is working (`trabajando`).
4. **Otherwise:** it is working if there was a recent activity signal. The last activity instant (`last_activity_at`) is updated on: a change of the screen fingerprint; a new event from the mapped agent (its `last_event_at` newer than the previous one, capped at `now`); a work marker on screen (`esc to interrupt`, state `ACTIVO` or `TRABADO`); or Claude's `busy`/`shell` status. Unless dead or Claude idle, it works while `now - last_activity_at < green_exit`; if there was never a signal, it stays `quieto`.

On a pane's first sweep the progress clock is initialised (`last_progress_at = now`), but `last_activity_at` stays null until the first signal arrives. The end of the last work stretch is also tracked: when the pane stops working (and there is no active error) `finished_at = now` is stored; if it works again, `finished_at` is cleared unless an error is in progress.

**Attention.** Evaluated in this order; the first matching condition wins:

| Priority | Condition | Attention | Reason |
|---|---|---|---|
| 1 | `pane_dead` = 1 | `te_necesita` | `te necesita: proceso terminado` |
| 2 | Pane state is `ESPERA` (asks permission or a question) | `te_necesita` | `te necesita: pide permiso` |
| 3 | `TRABADO`: the work marker is still on screen, not Claude idle/busy, and `stuck` passed without progress | `te_necesita` | `te necesita: trabado` |
| 4 | Error at the end (`ERROR` state) and less than `error_red` passed since the error began | `te_necesita` | `te necesita: error al final` |
| 5 | Finished (`finished_at` non-null), not seen, and eligible for review: an error in progress or category `agente` or `shell_ejecutando`, and less than `review_expires` (8 h) passed | `para_revisar` | `para revisar: terminó hace N min` (whole minutes) |
| 6 | None of the above | `nada` | — |

The reason is always shown in words: if no attention condition set a reason, it is `trabajando` when activity is `trabajando` and `quieto` otherwise. On a private pane the screen reason is replaced by `oculto por privacidad`.

**Error at the end.** The error starts when the pane state is `ERROR`; `error_since` is set the first time and so is `finished_at`. While `now - error_since < error_red`, attention is `te_necesita` for the error. The error clears when the pane works again or when the screen fingerprint changes (if it works again, `finished_at` is also cleared). If the error remains as the origin of a completion, the later review enters rule 5 even when the category is not an agent or shell.

**Automatic and manual seen.** "Seen" clears the amber of `para_revisar` at once. A pane counts as seen when:

- **Automatic (`source = tmux`):** there is a `finished_at` and either (a) the pane is active (`pane_active` and `window_active`), the session has attached clients (`session_attached > 0`) and the latest client activity (`client_activity`, from `list-clients`) is later than `finished_at`; or (b) the pane is in `typing` (section "You are typing"). At that moment the mark `(pane_key, finished_at)` is stored in `tmux_seen` and recorded as seen.
- **Manual (`source = web`):** from the page, "marcar visto" in the popover (or "marcar todo visto" on the window) calls `POST /api/tmux/seen`. The service marks the current `finished_at` of each requested pane; if a pane has no completion or was already seen, nothing is marked. The mark is stored in `tmux_seen` and amber clears immediately.

A `tmux_seen` mark only covers the completion with that `finished_at` (compared with 1e-6 tolerance); if the pane finishes again later, the old mark does not cover it. Marks are pruned after two days; muted windows do not affect seen.

**"You are typing".** Detection comes from the agent input box in the coloured capture (`capture-pane -e`):

- **Claude:** only the **last** line starting with `❯` (even with leading spaces or a `│` border) is inspected; earlier `❯` lines are prompts already sent and are not the box. The grey suggestion (`ESC[2m`) is cut, non-breaking spaces and borders are stripped, and `screen.typed_text` returns the real typed text on that line.
- **OpenCode:** it finds the bottom border `╹▀…` and the block of `┃` lines directly above it; the last line of the block is the agent · model status (not input) and the lines before it are the box. Dim or grey runs (placeholder) are dropped according to the SGR codes (dim `2`, grey `90`, greys 236–250 or near-grey truecolor), `┃` and non-breaking spaces are removed, and the lines are joined with newlines.

The collector keeps only `input_hash = SHA-1(typed_text)` on the pane (in memory; never the text) and `screen.normalize` removes the box text leaving only `❯`/`┃` (section 2), with no marker. On each sweep:

- The **first time** a pane is seen (`prev_input_hash` null) **does not count as typing** even if there is already text in the box; the hash is stored as the reference.
- If the non-empty hash **changes** relative to the previous sweep, `typing = True` and `typing_changed_at = now`; every change restarts the timer.
- If typing continues and the hash does not change for `typing_idle` seconds, `typing = False`. If the box becomes empty, `typing = False` immediately and the timestamp is cleared. If the text does not change between sweeps, it is not treated as new typing.
- While `typing`, the visible reason is `tú escribiendo` (it overrides the normal reason). It counts as **seen** if there is a pending `finished_at`: `seen_current` is set and the automatic mark is stored in `tmux_seen` (`source = tmux`), so `para_revisar` amber clears. It **does not turn green** or set activity `trabajando`: input changes are not screen changes (`screen_changed = hash_changed and not input_changed`) and do not update `last_activity_at` or `last_progress_at`; without another signal the pane stays `quieto`.
- When typing stops, the normal Model B state returns; the seen mark stays.

`typing` travels in `/api/tmux` (`pane.typing`) and in `now` of `/api/tmux/activity` (with `text = "tú escribiendo"`); the page shows typing panes at the top of "Ahora" and a `✍️ escribiendo` chip on their card. The tracker also keeps `last_typing_at` (last sweep with typing) and `input_sent_at` (when the box goes from having text to becoming empty); the indication detector uses them to decide the origin (`tuya`/`automática`) and the input-box fallback (section 11). The service hands `/api/tmux/activity` each pane's live attention (the views stored in `tmux.db` do not carry it): so a typing pane shows in `now` even when its screen does not change, first in the list. With the attention filter (`attention=1`), `now` shows the panes that need you or are for review, and also the typing ones, as presence.

**Combined colour.** The desired colour (`desired`) is chosen like this, in order:

1. Attention `te_necesita` → `rojo`.
2. Otherwise activity `trabajando` → `verde`.
3. Otherwise attention `para_revisar` → `ámbar` (`ambar`).
4. Otherwise → `gris`.

**Hysteresis.** The shown colour may not match the desired one immediately:

- On a pane's first sweep, the shown colour is the desired one.
- A desired change to `rojo` or `verde` applies instantly.
- A desired change to `ámbar` or `gris` (from another colour) waits: it is recorded as pending and applies only if it persists for `color_entry` seconds; if the desired colour changes before that, the pending timer restarts.
- A manual "seen" that leaves the desired colour at `gris` (`seen_current` true with desired `gris`) applies instantly, without waiting for hysteresis.
- If the desired colour matches the shown one again, any pending change is cancelled.

**Parameters on sweeps with floors.** The service builds the tracker once with `Params.for_sweep(s)`, where `s` is `[tmux] local_interval` (default **5 s**). Thresholds have floors and grow with the sweep interval:

| Parameter | Formula | Value with `s = 5` (default) | What it controls |
|---|---|---|---|
| `sweep_s` | `s` | 5 s | Reference interval |
| `green_exit` | `max(24 * s, 120)` | 120 s (2 min) | How long `trabajando` lasts after the last activity signal |
| `color_entry` | `max(2 * s, 10)` | 10 s | Hysteresis for entering/leaving `ámbar` or `gris` |
| `stuck` | `max(120 * s, 600)` | 600 s (10 min) | No progress before `te_necesita: trabado` |
| `error_red` | `max(120 * s, 600)` | 600 s (10 min) | How long `te_necesita: error al final` lasts |
| `review_expires` | `8 * 3600` | 28,800 s (8 h) | How long a `para_revisar` lasts without being marked seen |
| `typing_idle` | `max(3 * s, 15)` | 15 s | No input changes before leaving `tú escribiendo` |

### Window colour and counters

- In `/api/tmux`, a window's activity colour (`activity`, and its alias `light`) is `verde` if any pane is `trabajando`, otherwise `ámbar` if any pane is `para_revisar`, otherwise `gris`. It is not the old "worst colour": attention lives separately in `needs` (panes with `te_necesita`) and `review` (panes with `para_revisar`). `dots` is the list of combined pane colours in template index order.
- `counts` carries the Model B counters —`te_necesita`, `para_revisar`, `trabajando`, `quietos`— and also keeps the old `rojo`, `ambar`, `verde`, `gris` for compatibility. `quietos` adds activity `quieto` and `muerto`.
- `mool tmux status` prints per window the activity and the `🔴 needs` / `🟡 review` badges, and per pane both axes; at the end it prints the four Model B counters.
- In the MCP tool with `only_attention=true`, only panes with colour `rojo` or `ámbar` remain, empty windows and sessions are pruned, and the colour counters are recalculated from the remaining panes.

Source: `hub/tmux/attention.py` (`Params.for_sweep`, `AttentionTracker.update`, `AttentionTracker._shown_light`, `_finished_matches`, `last_typing_at`, `input_sent_at`), `hub/tmux/screen.py` (`typed_text`, `normalize`), `hub/tmux/collector.py` (`_input_hash`), `hub/tmux/service.py` (`TmuxService._collect_typing_events_locked`, `TmuxService._record_phrase_event`, `TmuxService._update_attention_locked`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`, `TmuxService._apply_sweep`), `hub/tmux/model.py` (`api_document`, `PaneView.light`), `hub/tmux/store.py` (`tmux_seen`, `tmux_muted`, `mark_seen`, `load_seen`, `set_muted`, `load_muted`), `hub/tmux/collector.py` (`parse_client_activity`), `hub/cli.py` (`cmd_tmux_status`), `hub/mcp_server.py` (`_get_tmux_overview`).

## 6. "Cambió hace X"

On each sweep, `fingerprint` computes a **SHA-1** fingerprint for each pane over the normalized capture (without colours or the grey suggestion), after `_normalized_screen` ignores noise that changes on its own:

- drops the spinner character at the start of a line (keeping indentation);
- replaces clocks (`HH:MM` or `HH:MM:SS`) with `<time>`;
- replaces token counters (`123 tokens`, `1.2k tokens`) and arrow counters (`↓ 123`) with `<tokens>`;
- replaces durations (`12s`, `1m 30s`, `2h`) with `<dur>`;
- replaces percentages (`34%`) with `<pct>`.

The result (SHA-1 hex) is stored as `content_hash`.

For each pane (`<host>/<pane_id>`) the last fingerprint and the last change moment (`changed_at`) are remembered:

- **First time the pane is seen** (it was not in the previous sweep, or the process just started): `changed_at = 0`, so `changed_ago_s` is **null** (unknown). It is not taken from `window_activity`.
- **The fingerprint changed** relative to the previous sweep: `changed_at = now`.
- **The fingerprint is the same**: the previous `changed_at` is kept.

If a pane disappears in a sweep, it is forgotten: if it appears again, it is treated as the first time. The API exposes `changed_ago_s` as whole seconds from `changed_at` to `now` (never negative; if `changed_at` is 0, it is null). In the view it is shown as "cambió hace X" or "—" the first time.

**Why a clock or a spinner no longer resets the counter:** the fingerprint is computed on the normalized capture, and `_normalized_screen` masks spinners, clocks, counters, durations and percentages before SHA-1; those variations no longer change the hash or reset `changed_at` or the section 5 thresholds. Any other text change still does.

**Window last activity:** in `api_document`, for each window it looks at panes with a non-null `changed_ago_s` and chooses the one with the smallest `changed_ago_s` (the most recent change). It is published as `last_activity`: `{key, command, changed_ago_s, phrase}`, with that pane's phrase. If no pane has `changed_ago_s`, it stays `null`.

Source: `hub/tmux/signals.py` (`_normalized_screen`, `fingerprint`, `SignalTracker.update`), `hub/tmux/model.py` (`_age`, `api_document`), `hub/tmux/service.py` (`TmuxService._apply_sweep`).

## 7. How the text sent to Qwen is built

Before sending a screen to an LLM it is cleaned, redacted (secrets are masked) and cut from the tail. For a private pane no context is built and no request is made.

### Capture, cleaning and character cap

The starting text is the normalised capture (section 2; in memory). That capture has nothing from the input box: `screen.normalize` removes the text (leaving only `❯`/`┃`, no marker); `typed_text` is used only for the `input_hash` of "you are typing" detection. The order is:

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
- **`hide_project_names`**: it is in the `[workspace]` section of the config (not `[tmux]`) and defaults to `false`. If `true`:
  - `masked_label` returns `hidden:` followed by the first 16 hex characters of a SHA-256 of the name (if not empty); it is used for the project, the window name/label and the location.
  - A window's served `mute_key` becomes `host:session:#<sha1(window_name)[:10]>` (stable and without the real name); write operations (`seen`, `mute`, `order`) accept that served key and resolve it to the real internal key.
  - `mask_visible_names(text, names, true)` replaces, case-insensitively and as a whole word only, each known real window/folder name with its `hidden:<hash>` alias in visible API, view and live-panel texts: `phrase`, `detail`, `reason`, `reasons`, window summary, `phrase_error`, `frase`/`escribiendo`/`estado` events and their texts; live-panel labels and windows use the alias. A private pane already has an empty project and `oculto por privacidad` texts.
  - In what is sent to Qwen, window and folder names are replaced by their alias in the signal-summary location (`proyecto hidden:…` / `carpeta hidden:…`), in the window name of the summary request and in the pane phrases being summarised (`_summarize` and `_record_phrase_event`); the screen context carries nothing from the input box (neither text nor marker) and the API key is never stored.
  - `path`, `title` and `command` are not masked in the database (`path` and `title` do not leave through the API; `command` is served as is).
- **What is never sent to the LLM**: the full raw capture (only the cleaned, redacted, capped tail goes); nothing from a private pane (there is no request); messages from a remote or unmapped agent session (only mapped local sessions are read); the API key; unredacted secrets (all screen and agent text goes through `redact` before leaving). The signal summary attached to the request includes `categoría`, `comando`, `estado`, `luz`, `motivos` and `ubicación`; it does not include `path`, `title` or `project`.
- **The LLM key**: it is read on every call with `read_key(key_file, key_var)`: `.env`-style file (lines `NOMBRE=valor`, `#` comments, optional `export`, single or double quotes around the value, the last occurrence wins). If there is no file or variable, the request goes out without `Authorization`. It is never stored in `config.toml` or `tmux.db`, nor printed in logs or errors.

Source: `hub/tmux/context.py` (`clean`, `build`, `tail_lines`, `AGENT_SECTION`), `hub/tmux/screen.py` (`normalize`, `typed_text`), `hub/tmux/collector.py` (`_input_hash`), `hub/tmux/model.py` (`mask_visible_names`, `served_window_key`), `hub/tmux/redact.py` (`redact`, `_PRIVATE_KEY_RE`, `_JWT_RE`, `_PROVIDER_KEY_RE`, `_BEARER_RE`, `_ENV_LINE_RE`, `_LONG_TOKEN_RE`, `REDACTED`), `hub/tmux/agents.py` (`load_claude_sessions`, `map_other_agents`, `provider_of`, `last_messages`, `session_counts`), `hub/tmux/signals.py` (`is_private`, `load_denylist`, `SignalTracker._evaluate`), `hub/config.py` (`masked_label`), `hub/tmux/llm.py` (`read_key`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `private_phrase`, `TmuxService._apply_sweep`, `TmuxService.pane_tail`).

## 8. The literal prompt

The prompts and user-message templates below are literal and stay in Spanish: they are the exact text sent to Qwen. The prompt no longer asks for `semaforo`: the LLM does not propose a colour.

### System prompt for the per-pane phrase

```text
Recibís la pantalla de un pane de tmux. Respondé SOLO un objeto JSON con la forma {"frase": "...", "detalle": "...", "categoria": "..."}, sin texto adicional ni bloque de código. La frase y el detalle van en español; respetá el formato y el tope de caracteres de la pista. La frase dice el dato concreto más importante del momento, nunca una frase genérica como "monitorea el sistema". El detalle resume los datos concretos que se ven: números, nombres de tests, último comando. No copies secretos, claves, tokens ni rutas largas. El campo opcional "categoria" es tu corrección de la categoría programática si la ves mal; debe ser una de: agente, monitor_sistema, monitor_flujo, servidor, shell_ejecutando, shell_inactiva, editor, ssh, otro; omitilo si está bien. Ejemplos: "CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python", "4 roles: 1 activo, 3 quietos", "claude completó 3 pasos y espera permiso".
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

`<light>` is the combined colour from the attention tracker (section 5). The `<contexto>` is what `context.build` returns (section 7): it never contains anything from the input box (neither text nor marker), because `screen.normalize` removes that text leaving only `❯`/`┃`. Under `hide_project_names`, window and folder names in the signal summary and in the window summary use their `hidden:<hash>` alias.

Validation of the phrase response:

- Up to **2 attempts** are made (`range(2)`): if the response is not useful, it is requested again.
- The first valid JSON object is sought: starting from every occurrence of `{` with Python's JSON decoder, and the first one that is an object (a `dict`, data with braces) is accepted. If there is none, the attempt is invalid.
- The object must have **`frase`**: text type, non-empty after trimming spaces. If missing or not matching, the attempt is invalid. Neither `semaforo` nor any other field is required anymore.
- `motivo` is optional (the prompt no longer asks for it; kept for compatibility, default `""`); if not text, it is converted to text; surrounding spaces are trimmed. It is not used for the colour or for the pane's visible reason.
- `detalle` is optional (default `""`): concrete data for the pane detail; if not text it is converted; it is cut at **300 characters**.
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
- It is cut to the first **120 characters** and redacted.
- If it ends up empty, it returns error `respuesta inválida del LLM` (there is no retry for the summary).
- No JSON is requested for the summary; the request is one line of text.

The LLM client always sends `max_tokens` **200** (the default of `complete`), `temperature` **0.2**, `stream` set to `false` and `chat_template_kwargs: {"enable_thinking": false}`. The endpoint is the server URL with no trailing `/` followed by `/chat/completions`.

Source: `hub/tmux/llm.py` (`SYSTEM_PANE`, `SYSTEM_SUMMARY`, `CATEGORY_LIMITS`, `KIND_HINTS`, `_llm_category`, `phrase_for_pane`, `_first_json_object`, `_validated_phrase`, `_one_line`, `summary_for_window`, `QwenClient.complete`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService.refresh_phrases`).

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
- It builds the candidate list with every pane that has signals. For each one it keeps: `key`, its current colour (`sig.light`, already combined by the attention tracker from section 5), its `content_hash`, the last stored phrase (if any) and whether it is a "new red" (`sig.light == rojo` and there is no previous phrase or the previous phrase did not have `light == rojo`).
- `Scheduler.due` decides whether a request is due:
  - if there is no previous phrase: **yes** (always);
  - if the previous phrase's `content_hash` equals the current one: **no** (the same screen is never requested again);
  - if the hash changed: **yes**, only if the minimum interval has passed since `generated_at` of the last phrase, according to the current combined colour:

| Current colour | Minimum interval |
|---|---|
| rojo | **20 seconds** |
| ámbar (`ambar`) | **60 seconds** |
| verde | **60 seconds** |
| gris | **300 seconds** (5 minutes) |

- Priority order of the plan: new reds first (priority 0), then any pane that is not grey (priority 1), then greys (priority 2). Within the same priority, the oldest phrase first (smallest `generated_at`; a missing phrase counts as 0 and goes first).
- Before running, the list is filtered: if a pane has a retry recorded for later, it is excluded; if its window is muted, it is excluded too. Muted windows are the keys in `[tmux] muted` plus those in `tmux_muted` (section 11); their panes **never** reach the LLM, neither for the phrase nor for the window summary. How many panes remain in the plan is published as `queue` in the LLM status.
- **When the LLM is not requested again**: when the window is muted; when the `content_hash` did not change; when the interval for its colour has not passed yet; when it is waiting for a retry after a recent failure; when it is a private pane (resolved locally with the programmatic privacy phrase from section 7, without building context), or when it is a `shell_inactiva` (resolved locally with `shell · <ubicación>`, also without the LLM).

### How each request runs and what happens on failure

- Each candidate is a job on its own thread. Before running it, the thread sleeps a random time between 0 and **2.0 seconds** (jitter, so they do not all go out together).
- For a non-private pane that is not `shell_inactiva`: if it is local and has a mapped agent, its last messages are read; context (section 7) and the signal summary are built; `phrase_for_pane` is called; the result gets `content_hash` equal to the signals' hash at that moment. The phrase text is cut to its category cap (section 8) and its corrected category is stored as described in section 4. The pane's colour does not come from the LLM.
- Exceptions: if the scheduler catches `LLMUnavailable`, it builds an empty phrase with that error; if it catches any other exception, it logs the error and builds an empty phrase with the exception text. If what it returns is not a phrase, it replaces it with error `respuesta inválida del LLM`.
- With the results:
  - If the phrase comes with `error` and no text, a retry is recorded for that pane starting at `now + 60.0` seconds (`RETRY_AFTER`, fixed in the code). Otherwise that retry is cleared.
  - If the phrase comes with an error and no text but there was a previous phrase, the previous one is **kept** (its text, reason, age, server and hash) and only the new `error` is stored.
  - The phrase is stored in `phrases` and in memory.

### Window summary and its fallback without LLM

After processing phrase results, the "touched" windows (those where a phrase job finished; muted ones never get here) are updated:

- All current phrases of the panes in that window are gathered (same host, session and window id).
- `_summarize` calls `summary_for_window` with the window name and the non-empty phrase texts. If it returns text, that is the summary and it is stored in `summaries` (key `<host>/<session>/<window_id>`).
- If the LLM is unavailable (`LLMUnavailable`), or there are no pane phrases, or the response is empty, the **fallback without LLM** is used: `fallback_summary` builds the text from the window panes' signals.
  - For each pane it takes its `(state, light)` pair. Each part's text comes from the colour if valid: rojo → `pide permiso`, ámbar → `espera instrucción`, verde → `trabajando`, gris → `inactivo`. If the colour were invalid, it uses the state: ESPERA → `pide permiso`, ACTIVO → `trabajando`, ERROR → `con error`, MUERTO → `muerto`, TRABADO → `trabado`, QUIETO → `inactivo`; if neither, `activo`.
  - It counts how many panes have each label and orders them: first `pide permiso`, `con error`, `trabado`, `muerto`, `espera instrucción`, `trabajando`, `inactivo`; then the rest in alphabetical order.
  - The text is `<N> pane: <count> <label>, ...` (if N is 1 it says `1 pane`, otherwise `N panes`). If there are no panes, `sin panes`.
  - The fallback summary is stored with the current time (`generated_at = now`) and no server.

Source: `hub/tmux/llm.py` (`QwenClient.complete`, `QwenClient.status`, `QwenClient.requests_per_min`, `LLMServer`, `fallback_summary`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.due`, `Scheduler.plan`, `Scheduler.run`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService._resolve_category`, `TmuxService._phrases_loop`, `TmuxService.muted_keys`), `hub/tmux/attention.py` (`AttentionTracker.update`).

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
| `history_days` | `7` | Days the state/colour history and `tmux_feed` events are kept. |
| `feed_hours` | `24` | Hours of history shown by the live panel and returned by `/api/tmux/activity` without `before` or `since` (capped at `history_days * 24`; if higher, a warning is logged and it is clamped). |
| `denylist_file` | `"~/.moolmesh/privacy-denylist.txt"` | File with one privacy term per line. |
| `dashboard_url` | `""` | Base for the agent link in `/api/tmux`: it builds `<base>/?session=<session_id>`. Empty leaves `/?session=<session_id>`. |
| `ssh_options` | `[]` | Extra `ssh` arguments, inserted before the host (for example `["-p", "<port>"]`). |
| `muted` | `[]` | List of muted window keys `"host:session:window"` (the same `mute_key` as the API). They are added to those muted from the page in `tmux_muted`; muted windows never reach the LLM and do not appear in the live panel. |
| `llm_servers` | `[]` | List of LLM servers in `[[tmux.llm_servers]]`, in failover order. Each entry has `name`, `url`, `model`, `key_file` and `key_var` (all text). With no entries there is no LLM. |

Validation: if a value is invalid (wrong type, number less than or equal to 0, etc.) a warning is logged and the default is used. If `feed_hours` exceeds `history_days * 24`, a warning is logged and it is clamped to `history_days * 24`. If an `llm_servers` entry is malformed, the whole list becomes empty. Default keys are not written to `config.toml` when they do not change (a config without tmux stays the same).

Outside `[tmux]`: `[workspace] hide_project_names` (default `false`) masks the visible project name (section 7).

### Constants fixed in the code

- **State thresholds** (`SignalTracker.__init__`): `stuck_after = 600` s (**10 min**), `silent_after = 600` s (**10 min**), `idle_agent_after = 7200` s (**120 min**, 2 h). `SignalTracker` computes the pane's base state (`ACTIVO`, `TRABADO`, `ESPERA`, `ERROR`, `QUIETO`, `MUERTO`); the attention tracker from section 5 uses its own parameters separately.
- **Attention tracker** (`Params.for_sweep(s)`, with `s = local_interval`, default 5 s): `green_exit = max(24*s, 120)` → **120** s; `color_entry = max(2*s, 10)` → **10** s; `stuck = max(120*s, 600)` → **600** s; `error_red = max(120*s, 600)` → **600** s; `review_expires = 8 * 3600` → **28,800** s (8 h); `typing_idle = max(3*s, 15)` → **15** s. Details are in section 5.
- **Text windows for detecting signals** (`bottom`): last **15 non-empty lines** for waiting and activity; last **6 non-empty lines** for shell error.
- **Fixed lists**: `SHELLS` = `bash`, `zsh`, `sh`, `fish`, `dash`; `AGENT_COMMANDS` = `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi`.
- **Colours**: the four `light` values are `rojo`, `ambar`, `verde` and `gris`; the API document uses `version` **1**. Combined colour and hysteresis are described in section 5.
- **Minimum intervals per colour** (`MIN_INTERVAL`): rojo **20** s, ámbar **60** s, verde **60** s, gris **300** s.
- **Scheduler and feed pacing**: retry after error `RETRY_AFTER = 60.0` s; per-job jitter between 0 and **2.0** s; the phrase thread waits **5.0** s between passes; pruning is attempted every **3600** s; `prune` uses **86400** s per day. A `frase` event in `tmux_feed` is limited to one every `PHRASE_FEED_MIN_INTERVAL = 150.0` s per pane (comparing normalised text: `HH:MM` clocks and collapsed whitespace); an `escribiendo` is recorded only on the transition from not typing to typing. Indication detector: `INDICATION_COLLAPSE_WINDOW = 10.0` s (same-pane indication collapse), `INDICATION_TYPING_WINDOW = 30.0` s (window for origin `tuya`), `INDICATION_FALLBACK_SWEEPS = 2` sweeps for the input-box fallback, `INDICATION_MATCH_WINDOW = 20.0` s to avoid duplicating an indication already seen in `events.db` and `INDICATION_TEXT_MAX = 80` message characters.
- **LLM client** (`QwenClient`): timeout **120** s, `max_tokens` **200**, `temperature` **0.2**, `stream=False`, `chat_template_kwargs={"enable_thinking": False}`, `requests_per_min` window of **60** s, endpoint `/chat/completions`. Up to **2** attempts per phrase in `phrase_for_pane`; summaries do not retry. The summary is cut at **120** characters; the phrase is cut at its category cap (`CATEGORY_LIMITS`: between 60 and 120, see section 8); the detail is cut at **300** characters.
- **Categories and processes**: under each pane up to **20** process names are inspected (`_MAX_PROCS`); interpreters are `bash`, `sh`, `zsh`, `python`, `python3`, `node`; local `ps` has a **10** s timeout. Phrase character limits and the category detection lists are in section 4 and in the section 8 table. The probable agent mapping and its caches are detailed in section 7.
- **Live panel** (`activity.py`): `NOW_ACTIVE_S = 60` s (recent change), `NOW_MAX = 12` entries in "Ahora", `DEFAULT_FEED_HOURS = 24.0` h (configurable with `feed_hours`), `DEFAULT_HISTORY_DAYS = 7.0`, `DEFAULT_LIMIT = 100`, `MAX_LIMIT = 500`, `LABEL_WORDS = 6` words for the label and `TYPING_TEXT = "tú escribiendo"`; the page panel polls every **5.0** s.
- **Collector**: local `list-panes` timeout **10** s; each local `capture-pane` timeout **10** s; total `ssh` timeout **20** s; `ConnectTimeout=5` and `BatchMode=yes`; the remote script prefixes `/opt/homebrew/bin:/usr/local/bin` to `PATH` and runs `ps -eo pid=,ppid=,comm=,args=` (marker `@@MOOL-PROCS@@`).
- **Cleaning and redaction**: **3** or more spaces become **2**; the long-string rule starts at **32** characters; `Bearer` requires **8** characters; `sk-` tokens **16**, `gh*_`/`github_pat_` **20**, `xox?-` **10**, `AKIA` **16**; project hash suffix `hidden:` + **16** hex characters; `/api/tmux/pane` tail of **40** lines.
- **Database**: `0600` permissions; history and `tmux_feed` retention defaults to `history_days` (configurable; see table); `tmux_seen` is pruned after **2 days**; `tmux_muted` and `tmux_order` are never pruned. Valid window keys have the form `host:session:window` (three non-empty parts, no spaces in host/session, not starting with `@` or `%`); under `hide_project_names` the surface serves `host:session:#<sha1(name)[:10]>` and write operations resolve that served key to the real one.

Source: `hub/config.py` (`HubConfig`, `_tmux_positive_float`, `_tmux_positive_int`, `_tmux_str_list`, `_tmux_llm_servers`, `masked_label`, `tmux_feed_hours`), `hub/tmux/signals.py` (`SignalTracker.__init__`, `bottom`, `SHELLS`, `AGENT_COMMANDS`, `_normalized_screen`), `hub/tmux/attention.py` (`Params.for_sweep`), `hub/tmux/model.py` (`LIGHTS`, `api_document`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.__init__`, `Scheduler.due`), `hub/tmux/agents.py` (`user_messages_since`), `hub/tmux/service.py` (`RETRY_AFTER`, `PHRASE_FEED_MIN_INTERVAL`, `TYPING_FEED_TEXT`, `INDICATION_COLLAPSE_WINDOW`, `INDICATION_TYPING_WINDOW`, `INDICATION_FALLBACK_SWEEPS`, `INDICATION_MATCH_WINDOW`, `INDICATION_TEXT_MAX`, `TmuxService._collect_indication_events_locked`, `TmuxService.refresh_phrases`, `TmuxService._phrases_loop`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`), `hub/tmux/http.py` (`MAX_WRITE_BODY`, `check_write_request`, `handle_write`), `hub/tmux/llm.py` (`QwenClient.__init__`, `QwenClient.complete`, `phrase_for_pane`, `_validated_phrase`, `_one_line`, `CATEGORY_LIMITS`), `hub/tmux/collector.py` (`collect_local`, `collect_remote`, `remote_script`, `descendant_procs`, `_MAX_PROCS`, `_INTERPRETERS`, `_local_ps`), `hub/tmux/activity.py` (`activity_document`, `NOW_ACTIVE_S`, `NOW_MAX`, `DEFAULT_FEED_HOURS`, `DEFAULT_LIMIT`, `MAX_LIMIT`, `LABEL_WORDS`, `TYPING_TEXT`), `hub/tmux/context.py` (`clean`, `build`), `hub/tmux/redact.py` (`redact`), `hub/tmux/store.py` (`TmuxStore.__init__`, `save_indication_event`, `prune`), `hub/tmux/service.py` (`TmuxService.pane_tail`), `hub/dashboard/static/tmux.html` (`POLL_MS`).

## 11. Where to see it

### The `/tmux` view

The dashboard serves `hub/dashboard/static/tmux.html` at `/tmux` when `[tmux] enabled = true`; if it is not enabled, that route and the API routes answer 404. The page consumes `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane` and sends `POST` to `/api/tmux/seen`, `/api/tmux/mute` and `/api/tmux/order`.

- **Custom tab order:** each card has a drag handle (⠿) in its header; only the handle starts a drag (pointer events: mouse and touch), with a dashed slot where it will land, and only within the same session. With the handle focused, ↑/↓ moves it one place; there are also up/down buttons and 📌 "pin to top". The order is saved on the server (`POST /api/tmux/order`, table `tmux_order`), so it is the same in every browser. It is visual only: tmux numbers do not change, the panes inside a card stay in index order and the live panel is not reordered. A new window goes last, by index. "Back to tmux order" shows per session when there is a custom order (`custom_order`). While dragging, the automatic refresh does not reorder the grid.
- **Tab numbers:** each card header always shows `N · name` (also when muted or collapsed); panes, the live panel and the popover use `window.pane`.

- **Top counters:** `te necesitan`, `para revisar`, `trabajando` and `quietos`, from `counts`.
- **Window card (tab):** coloured label with `label`; **activity** dot (`activity`); `🔴 n` badge when `needs > 0` and `🟡 n` badge when `review > 0`; red border **only** when `needs > 0`; a dot strip below the title with one dot per pane in order (`dots`), each dot with `title` = the pane's `tmux_id`; **"marcar todo visto"** button when `review > 0` (calls `POST /api/tmux/seen` with `{"window": mute_key}`); and a **🔕/🔔** button to mute or reactivate the window (`POST /api/tmux/mute`).
- **Muted window:** collapsed (its body with summary and panes is hidden) and dimmed, showing its activity dot and its `🔴 n` if a permission is pending (muting never hides a permission). The button becomes 🔔 and one click reactivates it.
- **Pane:** dot with the combined colour (`light`) and the reason in words (`reason`). If the pane is `typing`, the reason is `tú escribiendo` and the card shows the **`✍️ escribiendo`** chip (in any category). The popover also shows the detail, redacted tail, location, agent, attention/activity and, if `attention == "para_revisar"`, the **"marcar visto"** button (`POST /api/tmux/seen` with `{"keys": [key]}`).
- **Main-view filters:** the same category chips (`agente`, `monitor del sistema`, `monitor de flujo`, `servidor`, `shell ejecutando`, `shell inactiva`, `editor`, `ssh`, `otro`) as an optional filter, off by default (everything visible); stored only in the browser (`localStorage`, key `tmux:main-filters`). The "solo lo que requiere atención" checkbox remains available and uses `tmux-only-attention`.
- **Title and favicon:** `document.title` is `(n) Terminales` with `n = te_necesita + para_revisar` (no parentheses when 0). The favicon is drawn on a `canvas`: red dot if there is any `te_necesita`, amber if there is only `para_revisar`, grey if there is no attention.

### The live panel (the right sidebar)

- **Shape:** fixed vertical bar on the right (`position: fixed`, `right: 0`, `top: 0`, `bottom: 0`), **320 px** wide by default and full height; its left edge can be dragged to change only the width (pointer events, minimum 220 px, maximum 50 % of the viewport, remembered in `localStorage`, double click goes back to 320 px), with its own internal scroll; the main area leaves the margin on the right. It has a button to collapse it to a **28 px** strip with another button to open it; the collapsed state is stored in `localStorage` (`tmux:live-collapsed`). On narrow screens (**less than 900 px**) it becomes a drawer closed by default that opens with the floating **"En vivo"** button.
- **Deterministic project colour labels:** `labelColor(label)` is a stable 32-bit FNV-1a hash of the label text (offset `0x811c9dc5`, prime `16777619`, `Math.imul`) indexing **12 curated colours** (`#0277BD`, `#5C6BC0`, `#7E57C2`, `#AB47BC`, `#D81B60`, `#EC407A`, `#29B6F6`, `#00ACC1`, `#4DB6AC`, `#8D6E63`, `#657633`, `#64748B`); they avoid the traffic-light hues (red, amber, yellow, green). The label follows the style of the pane chips: a faint background of the project colour (alpha 0.16), a border tinted with the same colour and text in the theme's normal colour, with AA contrast verified for all 12 colours. The `LABEL_PALETTE` block and `labelColor` are commented and reusable; the same label always gets the same colour across reloads and restarts.
- **Entries:** each live-panel entry shows, on the left, `[label] [dot] tmux_id · text · hace X`. In "Ahora" the text is the first **6 words** of the phrase (or the command if there is none) or `tú escribiendo` when the pane is typing; in "Actividad" it depends on `kind`: `estado` (the transition), `frase` (the phrase text, slightly dimmer: class `side-entry-frase`, opacity 0.82 and secondary text colour), `escribiendo` (`✍️ tú escribiendo`) or `indicacion` (`📨 recibió indicación (tuya|automática): …`, with its own dim style: class `side-entry-indicacion`, opacity 0.76 and secondary text colour). On a private pane the label and text are `oculto por privacidad`; under `hide_project_names`, `label`, `window` and visible texts use their `hidden:<hash>` alias (section 7).
- **"Ahora" (top):** lists panes in state `ACTIVO`, those that changed less than **60 seconds** ago and those that are `typing`, up to **12** entries. JSON fields: `key`, `host`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `changed_ago_s`, `text`, `typing`. On the page, `typing` panes appear **at the very top** with `text = "tú escribiendo"`; muted windows are excluded.
- **"Actividad" (bottom):** history for the last `feed_hours` hours (24 by default) merging `history` rows (`kind = "estado"`) with `tmux_feed` events (`kind = "frase"`, `"escribiendo"` and `"indicacion"`), newest first, up to `limit` entries (100 by default, maximum 500). Fields: `ts`, `ago_s`, `key`, `host`, `kind`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `text`. The page groups history by age and local date: **hace minutos** (<10 min), **última hora** (up to 60 min), **hoy** (same calendar day), **ayer** (previous day) and **antes** (older); empty groups are hidden. At the bottom of the panel it requests `GET /api/tmux/activity?before=<oldest ts>&limit=100` while `more` is true, accumulates pages without duplicates and merges `since` polling without repeating entries. Category, project, attention and muted-window filters also apply to history.
  - **`estado` events:** the label comes from the `light` transition between the new row and the previous row for that pane: `→ verde` → `empezó a trabajar`; `verde → ámbar` → `terminó`; `→ rojo` → `te necesita`; `ámbar → gris` → `visto`; the rest keep the state-based labels (`pasó a trabajando`, `pide permiso`, `error al final`, `sin cambios hace rato`, `proceso terminado`, `terminó`, `pasó a <state>`). On a private pane it is always `oculto por privacidad`.
  - **`frase` events:** saved when an agent's redacted phrase actually changes (different normalised text: whitespace collapsed and `HH:MM` clocks normalised) and at most one every **150 seconds** per pane; attention changes are not limited by that interval. The text is shown in the dimmer style and is never screen text. **`escribiendo` events:** recorded only on the transition into typing and shown as `✍️ tú escribiendo`.
  - **`indicacion` events:** generated when a mapped agent receives an indication. The main source is **new user messages** in `events.db` (read-only): one grouped `user_messages_since` query for the mapped sessions, with a cursor per session; tool calls (`tool_name`), empty texts, `[empty user message]`, texts starting with `<` or `tool_result`/`[tool_result`, and messages without human text are ignored. As a **fallback** (when there is no message in `events.db`), when the input box becomes empty and the pane becomes `trabajando` within the next **2** sweeps (`INDICATION_FALLBACK_SWEEPS`), an indication without text (prefix only) is recorded; if a message in `events.db` already occurred near the empty event (`INDICATION_MATCH_WINDOW`, **20 s**), it is not duplicated. **Origin:** `tuya` if that pane had `typing` in the previous **30 s** (`INDICATION_TYPING_WINDOW`; uses `last_typing_at` and `input_sent_at`), otherwise `automática` (for example a message injected with `send-keys` or another process). **Text:** `📨 recibió indicación (tuya|automática): <first 80 characters of the message, redacted>` (`INDICATION_TEXT_MAX = 80`); on a private pane and in the input-box fallback it carries no text (prefix only). Under `hide_project_names` window/folder names are masked; it never goes to Qwen; muted windows neither generate nor store indications. They are stored in `tmux_feed` with `save_indication_event`, which **collapses** indications for the same pane within **10 s** (`INDICATION_COLLAPSE_WINDOW`) into a single row; they do not have the 150 s limit of phrases. With the attention filter active they are not shown.
  - **No movement / no history:** without the attention filter, if there are no recent entries in "Ahora", it shows `sin movimiento en X min · lo último: <label> <tmux_id> hace Y` (using the API's filtered `last` or the newest feed entry); if there is no history at all, `todavía no hay historial`; if filters hide all history, `sin resultados con estos filtros`. **With the attention filter active and nothing to show:** `nada te necesita ahora · lo último que te necesitó: <etiqueta> <tmux_id> hace X` (from `last_attention`), or `nada te necesitó todavía`. An empty “sin datos” is never shown.
- **Panel filters (stored in this browser, `localStorage` `tmux:live-filters`, and sent to the server):** the page builds the query with `hide_cats` (off categories), `hide_labels` (hidden projects), `only_label` (only this project), `attention=1` (attention switch) and `kinds` (according to the indications chip). The server applies those filters to `now`, `feed`, `last` and `last_attention` (also to history and "lo último"); changing any filter reloads the history from scratch. If the server is old and ignores the parameters, the page keeps filtering on the client as before.
  - **Category chips:** `agente`, `monitor del sistema`, `monitor de flujo`, `servidor`, `shell ejecutando`, `shell inactiva`, `editor`, `ssh`, `otro`. By default `monitor_flujo` and `monitor_sistema` are off (sent in `hide_cats`); a click turns a category on or off.
  - **Project filter:** chips with the same colour labels. A normal click hides that project (`hide_labels`); Alt+click or double click leaves **only that one** (`only_label`); **"mostrar todos"** clears the project filter.
  - **`indicaciones` chip:** on by default and persisted in `localStorage`; when off, `kinds` is built without `indicacion` (`estado,frase,escribiendo`) and indication events are hidden. When on, `kinds` includes `indicacion`. They render as `[label] [dot] tmux_id · 📨 recibió indicación (tuya): …` with its own `side-entry-indicacion` class and a dim style.
  - **"solo lo que te necesita o está para revisar" switch:** sends `attention=1` and leaves only events from the attention axis: panes/events with `te_necesita` (red) or `para_revisar` (amber), plus their resolutions `visto`/`resuelto`; it does not show indications, phrases or `escribiendo`. When there is nothing, it shows `nada te necesita ahora · lo último que te necesitó: <etiqueta> <tmux_id> hace X` (from `last_attention`) or `nada te necesitó todavía`.
  - **Muted windows:** windows with `muted = true` do not appear in the live panel and are excluded from `now`, `feed`, `last` and `last_attention`. Filters are stored only in this browser; 🔕, on the other hand, mutes the window for everyone and stops sending it to Qwen.
- **Refresh:** the page requests `GET /api/tmux/activity` every **5.0 seconds**. The first time without `since`/`before` (up to `feed_hours` hours) and with the filters; afterwards with `since` equal to the newest `ts` it already has and the same filters; backward paging uses `before=<oldest ts>`, `limit=100` and the same filters while `more` is true. New entries are added without duplicates (comparing `ts`, `key`, `kind` and `text`), with no old 60-entry cap; changing a filter discards the accumulated state and requests the initial load again.
- **Clicking an entry:** it looks for the pane card by its `key`. If it does not exist, it does nothing. If it exists, it opens its host and session accordions if they were closed, scrolls the page to the card (`scrollIntoView`) and highlights it for about **2 seconds** with a fading border/halo (`pane-flash` class).

### The `/api/tmux` API

`GET /api/tmux` returns the version 1 JSON document:

- Root: `version`, `generated_at` (epoch seconds), `counts`, `llm` (`servers`, `queue`, `requests_per_min`) and `hosts`.
- `counts`: `rojo`, `ambar`, `verde`, `gris` (compatibility) and `te_necesita`, `para_revisar`, `trabajando`, `quietos` (Model B).
- Each host: `host`, `local`, `status`, `error`, `scanned_at`, `sessions`; each session: `name`, `custom_order`, `windows` (windows already arrive in display order: the saved custom order when `custom_order` is true, and new windows last by tmux index).
- Each window: `index`, `name`, `id`, `label`, `mute_key`, `muted`, `light`, `activity`, `needs`, `review`, `dots`, `summary`, `summary_age_s`, `last_activity` and `panes`.
- Each pane: `key`, `pane_id`, `index`, `tmux_id`, `top`, `left`, `command`, `category`, `project`, `location`, `detail`, `state`, `activity`, `attention`, `typing`, `light`, `reason`, `reasons`, `finished_ago_s`, `seen`, `changed_ago_s`, `phrase`, `phrase_age_s`, `phrase_error`, `private` and `agent` (or null; when present, `provider`, `session_id`, `name`, `status`, `confidence`, `last_event_ago_s`, `url`).

Field details:

- `label` is the window's visible name (under `hide_project_names`, `name`, `label` and visible text are masked with `masked_label`/`mask_visible_names`); `mute_key` is `host:session:window name` normally and `host:session:#<sha1(name)[:10]>` under `hide_project_names`; `muted` says whether the real key is among the muted windows (`[tmux] muted` config plus `tmux_muted`).
- Under `hide_project_names`, `name` and `label` are `hidden:<16 hex of SHA-256>`, the served `mute_key` is `host:session:#<10 hex of SHA-1 of the name>`, and `mask_visible_names` replaces known real window/folder names with their alias in `phrase`, `detail`, `reason`, `reasons`, `summary`, `phrase_error`, `project` and `location`. The served `mute_key` is stable and POST requests accept it and resolve it to the real key (section "Write surface").
- The window's `activity` is its activity-dot colour (`verde` if any pane works, otherwise `ámbar` if any is for review, otherwise `gris`); `light` is its alias. `needs` and `review` count panes with `te_necesita` and `para_revisar`; `dots` are the panes' `light` in index order.
- A pane's `light` is the attention tracker's combined colour (section 5), not one proposed by the LLM. `activity`, `attention`, `typing`, `reason`, `finished_ago_s` and `seen` complete the two axes; `reason` is already redacted (it is `tú escribiendo` when `typing` is true). `reasons` keeps the short signal reasons.
- `summary` and `summary_age_s` come from the window's stored summary; if there is no summary, they are empty and null. `last_activity` is the pane that changed most recently (section 6) or null: `{key, command, changed_ago_s, phrase}`.
- `location` is computed by `hub/tmux/location.py` (section 4), `category` comes from the pane category (section 4) and `detail` is returned by the LLM with the phrase (section 8).
- `agent.confidence` is `exacto` (Claude through its registry) or `probable` (other providers by folder and activity; section 7); `agent.last_event_ago_s` is the number of seconds since that session's last known event, or null if unknown. `agent.url` is built with `dashboard_url` and `/?session=<session_id>`.
- Each pane also carries `tmux_id` (`window.pane`, the real tmux number), `top` and `left` (its position in the window, as position data only). Windows are ordered by index and panes by their tmux index (`pane_index`, 0, 1, 2…), not by their position on screen.
- The API does not include screen text. `/api/tmux/pane?key=<host>/<pane_id>` returns `{"key": ..., "lines": [...]}` with the last **40** cleaned, redacted lines of the in-memory capture (the input box is served empty, only `❯`/`┃`, without text or marker); if the pane is private it returns `{"key": ..., "private": true}` without lines; if it does not exist, `{"key": ..., "error": "pane desconocido"}`. The standalone server always answers 200 with JSON; the dashboard one follows its own routes.

### The `/api/tmux/activity` API

`GET /api/tmux/activity` returns the activity document (version 1): `version`, `generated_at` (epoch), `now`, `feed`, `more`, `last` and `last_attention`.

Query parameters:

- **No parameters:** returns the feed for the last `feed_hours` hours (24 by default, capped by `history_days`) and at most `limit` entries (100 by default).
- `since=<epoch>`: only events with `ts > since` (the page's incremental polling).
- `before=<epoch>`: previous page, only events with `ts < before` (backward paging).
- `limit=<n>`: page size; **100** by default, maximum **500**; an invalid or non-positive value uses 100.
- `attention=1` (also `true`, `yes`, `on`, case-insensitive): keeps only the attention axis: in `now`, panes with attention `te_necesita` or `para_revisar`; in `feed`, `estado` events with red/amber light and their resolutions (when light moves from red/amber to another colour: `visto` if it came from amber, `resuelto` if it came from red). It excludes indications, phrases and `escribiendo`. It applies to `now`, `feed` and `last`; `last_attention` is filtered by category/project/muted.
- `hide_cats=a,b`: comma-separated categories to exclude (the panel's off categories).
- `hide_labels=x,y`: comma-separated project labels to exclude.
- `only_label=z`: keeps only that project label.
- `kinds=estado,frase,escribiendo,indicacion`: comma-separated `kind` values to include; when absent all are included. With the indications chip off, the page sends `estado,frase,escribiendo`. Filters are applied on the server to `now`, `feed`, `last` and `last_attention`, and also to history and "lo último".
- If both `since` and `before` are given, `since` wins. `more` is true when there are more eligible events than fit in the page; `last` is the newest known event as `{label, tmux_id, ago_s}` (even if outside the feed window) or `null`; `last_attention` is the last state event with red/amber light that passes the category/project/muted filters, with the same shape, or `null` if none.

`now` lists panes in state `ACTIVO`, those that changed less than **60 seconds** ago and those that are `typing`, sorted by `changed_ago_s` ascending, up to **12**. Fields: `key`, `host`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `changed_ago_s`, `text` and `typing`; when the pane is typing, `text` is `tú escribiendo`. The page puts typing panes at the top of "Ahora". With `attention=1` only panes whose `attention` is `te_necesita` or `para_revisar` remain.

`feed` merges state events from `history` (`kind = "estado"`) with `tmux_feed` events (`kind = "frase"`, `"escribiendo"` and `"indicacion"`), newest first. Entry fields: `ts`, `ago_s`, `key`, `host`, `kind`, `tmux_id`, `window`, `label`, `category`, `light`, `state` and `text`. `frase` events are limited to one every 150 s per pane, `escribiendo` events are generated on the transition into typing and `indicacion` events collapse within 10 s per pane. With `attention=1`, resolution entries carry `text` `visto` or `resuelto`. Texts are already redacted (never screen text); on a private pane, label and text are `oculto por privacidad`. `hide_project_names` masks `name`/`label`/`window` and replaces real window/folder names in texts with their alias; `muted` excludes muted windows. Query retention uses `max(history_days, feed_hours)`; the feed is no longer limited to 30 minutes or 60 entries.

The route exists in the standalone server and in the dashboard when `[tmux] enabled = true` (otherwise 404, same as `/api/tmux`). It reads views with `load_views()`, history with `load_history()` and events with `load_feed()` from the store; to find the previous state of each transition it looks at the previous rows in the history. It passes muted windows from `muted_keys()` (config plus `tmux_muted`), `hide_project_names`, `feed_hours`, `before`, `limit`, and the filters `attention`, `hide_cats`, `hide_labels`, `only_label` and `kinds`.

### Write surface

There are three `POST` endpoints (`seen`, `mute` and `order`) that only write MoolMesh's own state in `tmux.db`; they **never** write to tmux, `events.db`, `workspace.db`, `github.db` or provider data. They exist in the standalone server and, with `[tmux] enabled = true`, in the dashboard; both use `check_write_request` and `handle_write` from `hub/tmux/http.py`.

- **`POST /api/tmux/seen`** — marks as seen:
  - JSON body with `{"keys": ["<host>/<pane_id>", ...]}`: marks each requested pane whose current `finished_at` exists and is not already seen; stores it in `tmux_seen` with `source = "web"`. 200 response: `{"ok": true, "marked": <count>}`.
  - Or JSON body with `{"window": "<host>:<session>:<window>"}`: marks every pane of that window (identified by a valid `mute_key`). 200 response: `{"ok": true, "marked": <count>}`.
  - If `keys` is not a list of strings, `window` is not a non-empty string, or the object carries neither, it answers 400 with `{"ok": false, "error": "..."}`. If `window` is text but does not have a valid `mute_key` shape or finds no panes, it marks nothing and answers 200 with `marked: 0`; `marked` may also be 0 when panes were already seen or had no completion.
- **`POST /api/tmux/order`** — custom card order of a session:
  - `{"host": "...", "session": "...", "order": ["host:session:window", ...]}` saves the order; keys must be valid `mute_key`s of that `host:session`, without duplicates and at most 500. Windows of the previous order missing from the list are kept at the end, in their relative order. `{"host": "...", "session": "...", "reset": true}` deletes the custom order (back to tmux order). 200 response `{"ok": true}`; an invalid shape gives 400.
- **`POST /api/tmux/mute`** — mutes or reactivates a window:
  - JSON body with `{"key": "<host>:<session>:<window>", "muted": true|false}`. With `true` it upserts into `tmux_muted` with the current `muted_at`; with `false` it deletes the row. 200 response: `{"ok": true, "muted": <bool>}`.
  - `key` must be text and `muted` boolean; otherwise 400. The key must have a valid `mute_key` shape (`host:session:window`, three non-empty parts, no spaces in host or session, and no part starting with `@` or `%`); otherwise 400 with `{"ok": false, "error": "clave inválida"}`.

Common `POST` rules:

- **Same origin:** if the `Origin` header is present, its scheme must be `http` or `https` and its `host:port` must match the `Host` header (case-insensitive); otherwise 403 `{"ok": false, "error": "origen no permitido"}`. If there is no `Origin` (for example `curl` or a local tool), it is accepted.
- **JSON required:** `Content-Type` must be `application/json` (parameters such as `; charset=utf-8` are allowed); otherwise 415. The body is limited to **16 KiB**; over that is 400. Invalid JSON, a non-object body or invalid fields give 400. Any other route gives 404.
- **Served keys:** under `hide_project_names`, windows are served with a hashed `mute_key` (`host:session:#<sha1(name)[:10]>`); `seen` (window), `mute` and `order` accept those served keys and resolve them to the real key with `resolve_window_key` before storing or looking up (they also accept real keys that match a known window).
- **Responses:** all are JSON (`Content-Type: application/json; charset=utf-8`) with a boolean `ok` and, on error, `error`; `POST` responses do not carry `Access-Control-Allow-Origin: *` (JSON `GET`s do). Seen and mute state is also written automatically to `tmux_seen` with `source = "tmux"` when applicable (section 5).

### `mool tmux status [--json]`

- If `~/.moolmesh/tmux.db` does not exist, or exists but has neither hosts nor stored views, it performs a single local sweep: `collect_local` with this machine's name, maps Claude sessions, applies the denylist and runs the panes through `AttentionTracker` with `Params.for_sweep(config.tmux_local_interval)`. It does not write to the database, does not query remote hosts and does not call the LLM; phrases stay empty.
- If the database already has data, it reads the stored views, summaries and muted windows (`store.load_muted()`) and adds them to `[tmux] muted`.
- Without `--json`: it prints one line per host whose state is not `ok`; per window a line `ventana <host> <session>:<index> · <label>  actividad: <activity>  🔴 <needs> 🟡 <review>`; per pane a line with the colour dot (`🔴`, `🟡`, `🟢`, `⚪`), `light`, state, `activity`, `attention`, `host session:window.pane`, command, `[project]`, the phrase text (or reasons separated by commas) and the age of the last capture in `s`/`m`/`h`/`d`; at the end, the Model B counters: `te_necesita: N  para_revisar: N  trabajando: N  quietos: N`.
- With `--json`: it prints the same document as `/api/tmux` with `api_document`, as indented UTF-8 JSON, passing the muted windows and `hide_project_names`; in `llm` it puts `{}` (the LLM client status is not queried).

### `mool tmux serve [--host H] [--port P]`

Starts a tmux-only HTTP server (without the daemon's other watchers), defaulting to `localhost` and port `5201`. It starts the tmux service and exposes:

- `GET /` → 302 redirect to `/tmux`.
- `GET /tmux` → the static `tmux.html` page.
- `GET /api/tmux` → the JSON document.
- `GET /api/tmux/activity?since=...&before=...&limit=...&attention=1&hide_cats=...&hide_labels=...&only_label=...&kinds=...` → the activity document (`since`, `before`, `limit` and the filters are optional; invalid values are ignored or use the default).
- `GET /api/tmux/pane?key=...` → the redacted tail (or the privacy notice / unknown pane).
- `GET /health` → `{"status": "healthy", "mode": "tmux-only", "version": <installed version>}`.
- `POST /api/tmux/seen`, `POST /api/tmux/mute` and `POST /api/tmux/order` → the write surface (above).
- Any other route → 404. JSON read responses carry `Content-Type: application/json; charset=utf-8` and `Access-Control-Allow-Origin: *`; HTML carries `text/html; charset=utf-8`.

It handles `SIGINT` and `SIGTERM`: it closes the server and stops the service threads.

### The MCP tool

`get_tmux_overview(only_attention: bool = False)` reads the latest snapshot stored in `~/.moolmesh/tmux.db` in read-only mode. It does not run tmux, does not call the LLM and never includes screen text. It returns the `/api/tmux` document (with `llm` empty: servers `[]`, queue 0 and requests per minute 0). Details:

- If the database does not exist, it returns `version` 1, empty `hosts`, zero counters and the note: `tmux observer has no data yet: enable [tmux] in config.toml or run mool tmux serve`.
- If the database is unreadable, it returns `version` 1, empty `hosts`, zero counters and `error: "tmux observer database is unreadable"`.
- It respects `hide_project_names` (masked names, labels and served keys) and the saved custom order. With `only_attention=true` it keeps only panes with colour `rojo` or `ámbar`, removes windows and sessions left empty (hosts are kept) and recalculates the colour counters (`rojo`, `ambar`, `verde`, `gris`) with the remaining panes.
- If the MCP process is outdated relative to the installed version, the response adds the `stale_server` key.

Source: `hub/dashboard/static/tmux.html` (`labelColor`, `LABEL_PALETTE`, `renderWindow`, `renderDialog`, `renderLiveFilters`, `updateTitleAndFavicon`, `renderSideEntry`, `activityFilterQuery`, `activityQueryString`, `reloadActivity`, `activityBucket`, `renderFeedList`, `renderNowList`, `lastAttentionInfo`, `attentionEmptyMessage`, `loadMoreActivity`, `pollActivity`, `typingChip`), `hub/dashboard/server.py` (`DashboardServer._make_handler`, `/tmux`, `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane` routes, `POST /api/tmux/seen`, `POST /api/tmux/mute`, `POST /api/tmux/order`), `hub/tmux/http.py` (`serve`, `_handler_for`, `check_write_request`, `handle_write`, `read_request_body`, `activity_payload`, `parse_since`, `parse_before`, `parse_limit`, `attention`, `hide_cats`, `hide_labels`, `only_label`, `kinds`, `WRITE_PATHS`, `MAX_WRITE_BODY`), `hub/tmux/activity.py` (`activity_document`, `_window_name`, `_feed_text`, `_entry_label`, `_normalize_feed_row`, `_mask_entry_text`, `is_attention_entry`, `last_of`, `NOW_ACTIVE_S`, `NOW_MAX`, `DEFAULT_FEED_HOURS`, `DEFAULT_LIMIT`, `MAX_LIMIT`, `LABEL_WORDS`, `TYPING_TEXT`), `hub/tmux/screen.py` (`typed_text`, `normalize`), `hub/tmux/collector.py` (`_input_hash`), `hub/tmux/agents.py` (`user_messages_since`), `hub/tmux/attention.py` (`last_typing_at`, `input_sent_at`), `hub/tmux/service.py` (`TmuxService.document`, `TmuxService.pane_tail`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`, `TmuxService.resolve_window_key`, `TmuxService._record_phrase_event`, `TmuxService._collect_typing_events_locked`, `TmuxService._collect_indication_events_locked`, `PHRASE_FEED_MIN_INTERVAL`, `TYPING_FEED_TEXT`, `INDICATION_COLLAPSE_WINDOW`, `INDICATION_TYPING_WINDOW`, `INDICATION_FALLBACK_SWEEPS`, `INDICATION_MATCH_WINDOW`, `INDICATION_TEXT_MAX`), `hub/tmux/model.py` (`api_document`, `served_window_key`, `mask_visible_names`), `hub/tmux/store.py` (`tmux_feed`, `add_feed_event`, `save_indication_event`, `load_feed`), `hub/cli.py` (`cmd_tmux_status`, `cmd_tmux_serve`), `hub/mcp_server.py` (`_get_tmux_overview`, `get_tmux_overview`), `hub/config.py` (`tmux_feed_hours`).
