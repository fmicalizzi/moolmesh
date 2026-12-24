# Tmux observer: decision sheet for the traffic light and attention

Español: [TMUX-decisions.es.md](TMUX-decisions.es.md)

> Decision sheet. The questions from the first version were closed on 2026-12-24 (section 4). It describes **the logic as it stands today** in the code (`hub/tmux/attention.py`, `signals.py`, `category.py`, `service.py`, `activity.py`) and proposes how to make it generic. It changes nothing by itself. Full reference: [`TMUX.md`](TMUX.md).

Each pane has two axes: **activity** (`trabajando` / `quieto` / `muerto`) and **attention** (`te_necesita` / `para_revisar` / `nada`). The colour comes from combining them: red if it needs you; otherwise green if it works; otherwise amber if it is for review; otherwise grey.

Times use S = local sweep interval (`[tmux] local_interval`, default 5 s). Thresholds scale with S and have a floor.

## 1. Decision table

| State or event | What triggers it | Threshold | What turns it off | Where it is seen | Type |
|---|---|---|---|---|---|
| **`trabajando`** (green) | 1) Claude with a local registry entry in `busy` or `shell`; 2) a new event from the session in moolmesh; 3) the screen changes (fingerprint without spinners, clocks or counters) or the `esc to interrupt` marker is present | Enters immediately | `green_exit` passes with no signals; if Claude's registry says `idle`, it leaves immediately | Pane, tab dot, `trabajando` counter, `Ahora`, history (`empezó a trabajar`) | Generic (point 1 exists only for local Claude Code) |
| **`quieto`** (grey) | No activity signal | `green_exit` = max(24·S, 120 s) = **2 min** | An activity signal | Pane, `quietos` counter | Generic |
| **`muerto`** | The pane process ended (`pane_dead`) | — | The pane comes back or closes | Pane in red | Generic |
| **`te necesita: pide permiso`** (red) | The last 15 lines contain `(y/n)`, `[y/N]` or `[Y/n]` (in any pane), or the detected agent's permission phrases (`needs_you` from the pattern registry; for Claude and OpenCode, `Permission required`, `Allow once`, `Allow always`, `Do you want to`) | Immediately | The text disappears | Pane, tab `🔴 n` and red border, counter, `Ahora`, history, attention filter; never hidden, not even when muted | Configurable: `~/.moolmesh/tmux-patterns.toml` |
| **`te necesita: te hizo una pregunta`** (red) | A quiet agent whose last message, after your last message in the session, ends with a question: in the **last paragraph** there are numbered options with a question, a decision phrase ("¿autorizo…", "¿querés que…", "should I…") or a trailing "?". A rhetorical question in the middle of the text does not count. If the previous instruction was `automática`, it is still red | Immediately (turns are re-read every 15 s) | `visto` or a new indication | Same as `pide permiso` | Configurable: `[question]` in the pattern registry. When in doubt, red; LLM confirmation is pending |
| **`te necesita: trabado`** | The work marker is still on screen with no fingerprint changes or events (does not apply to Claude with a registry) | `stuck` = max(120·S, 600 s) = **10 min** | Progress returns | Same as above | Generic |
| **`te necesita: error al final`** | Shell (or agent with `error` rules) with `Traceback`, `…Error:`, `error:`, `FAILED`, `command not found` or `Segmentation fault` in the last 6 lines | Red while `error_red` = max(120·S, 600 s) = **10 min**; afterwards it becomes `para_revisar` | The screen changes or it works again | Same as above | Generic (the rules are for shells in English) |
| **`para_revisar`** (amber) | The **`trabajando` → `quieto`** transition was seen in an `agente` or `shell_ejecutando` pane and the last instruction was **`tuya` or of unknown origin** (rule A), or an error that is no longer red. If it was **`automática`**, it stays grey (it remains in the history). The `@mool-role` role overrides it | Amber and grey wait `color_entry` = max(2·S, 10 s) to avoid flicker | `visto` (below) or it expires after **1 h** (`[tmux] review_expires_minutes`) | Pane, tab `🟡 n`, counter, browser title `(n)`, favicon, attention filter | Generic. Pending ones are saved in `tmux_review` (tmux.db) and survive a restart |
| **`visto`** | Automatic: the pane is active, its window active, the session has an attached client and the client had activity after `terminó`. Manual: `marcar visto`, `marcar todo visto` or opening the pane's popover on the web. Also: typing in the input box | Immediately (without `color_entry`) | A new `terminó` | Amber → grey; history (`visto`) | Generic |
| **`✍️ tú escribiendo`** | The input-box text changes between two sweeps (Claude: `❯` line without the grey suggestion; OpenCode: the `┃` box above the `╹▀` border). The text never leaves the process, only a fingerprint | Stops counting after `typing_idle` = max(3·S, 15 s) without changes | Stops typing or sends | Chip on the pane, `Ahora`, history; counts as seen | Semi-generic: depends on each agent's screen shape (today, Claude and OpenCode) |
| **`📨 recibió indicación`** | A new human message in the mapped session (events.db). Fallback: the box empties and the agent starts working | `tuya` if there was `escribiendo` in the previous 30 s; otherwise `automática`. Collapses if another arrives in less than 10 s | — (it is an event) | History (`indicaciones` chip); does not count as attention | Generic; "`automática`" makes sense especially if other processes send text to panes |
| **Qwen phrase** (`frase`) | A pane's phrase changes (ignoring the time) | At most one every 150 s per pane | — | History; pane text | Configurable: only with LLM servers configured |
| **`gris`** | Everything else: idle shells, quiet monitors and servers, quiet agents without a seen `terminó` (for example, after restarting the service) | — | — | Pane | Generic |

**Categories** (they decide who can stay `para_revisar`): `agente` if the command, a child process or a child's arguments (`node …/codex`) match an agent in the registry (claude, opencode, codex, gemini, qwen, pi, cursor-agent, agy/antigravity); `monitor_sistema` (htop, btop, top, nvtop…); `monitor_flujo` if the name contains `monitor`, `status`, `dashboard` or `watch`; `servidor` (tail, journalctl, uvicorn, node, names with `log`/`serve`/`daemon`); `editor`; `ssh`; idle or running shell. Qwen can correct the category. All lists come from `hub/tmux/patterns_default.toml` and are extended with `~/.moolmesh/tmux-patterns.toml` (`flow_words_extra = [...]`).

**Per-pane role (advanced, optional):** the tmux option `@mool-role` = `supervisado` (every finished turn is amber), `silencioso` (never amber) or `auto` (rule A, the default). Set with `tmux set-option -p|-w|-s @mool-role …`; never inferred from names or folders.

**What is configurable today:** `[tmux] local_interval` (scales all thresholds), `review_expires_minutes` (60), `muted` (mute tabs), `feed_hours` (24), `history_days` (7), `denylist_file`, `hide_project_names`, the LLM servers (local or cloud, see `TMUX.md`), the pattern registry, `@mool-role`, and per tab 🔕 and the order. **Not configurable:** `green_exit`, `stuck`, `error_red` and the categories that can stay amber.

## 2. The "waiting for instruction" case

**Before 2026-12-24:** every agent that was seen working and stayed idle for 2 min became amber until you looked at it, marked it or 8 h passed. **Now:** rule A with a 1 h expiry, optional roles and pending ones saved across restarts. The measurement below is from before the change.

**Measurement on a real machine** (77 panes; counts only):
- **Now:** 13 amber. 11 are agents (5 Claude with a registry and 6 OpenCode mapped as probable), 1 is a shell that finished a command and 1 is an old shell error. They finished between 0 and 72 min ago. 12 of the 13 are in windows of 4 to 6 panes, that is, agent teams.
- **Last 3 h:** 41 entries into amber in the history and 32 received indications: 13 yours and 19 automatic.
- **Last 24 h:** 16 `visto`, 14 automatic from tmux and 2 with the button.

**Reading:** most amber are turns of agents coordinated by other agents. That `terminó` is processed by another agent, not the person. For someone supervising by hand, amber is useful; for an orchestrated station, it is noise.

**Alternatives** (combinable):

| # | Rule | Pro | Con |
|---|---|---|---|
| A | Amber only if the last instruction was **yours** (automatic ones finish grey) | Attacks exactly the orchestrated case; uses a signal that already exists | If nobody ever looks at an orchestrator, nobody finds out it finished |
| B | Amber only if the turn lasted more than X (e.g. 2 min) or there were file-edit or test events | Trivial turns do not bother | More state; "lasted" depends on the mapping to moolmesh |
| C | **Per-pane or tab role** (`supervisado`, `orquestado`, `silencioso`), by config or by a button | Explicit and predictable | Has to be configured; one more role to explain |
| D | Amber that **expires earlier** (e.g. 15–30 min) | Trivial to implement | The "finished last night" is lost |
| E | Amber grouped by tab: a single `🟡` per tab with "n terminaron", without colouring each pane | Less visual noise | Per-pane information becomes secondary |

**Decided: A + C + D.** By default A applies (unknown origin → amber; when in doubt, warn). The `@mool-role` role forces `supervisado` or `silencioso`. Expiry is configurable, 1 h by default.

## 3. Onboarding (public version)

**No profiles in the program.** The default is rule A, without an LLM and with generic categories. Nothing from any particular station. The "profiles" are **example configurations** to copy, in `TMUX.md`:

| Example | What it changes | For whom |
|---|---|---|
| `supervisor` (the default) | Rule A; optional local LLM | Someone who works with few agents and looks at them one by one |
| `solo-alertas` | Agents with `@mool-role silencioso`; short `review_expires_minutes` | Someone who wants to hear only when something needs them |
| `silencioso` | Tabs muted with 🔕, plus `silencioso` | Shared machines or machines with sensitive data |

**Try it without touching your tmux:** `mool tmux demo` creates the disposable session `mool-demo`, with a fake agent working, one asking for permission, one finishing, a build error, an idle shell, a monitor and a server. `mool tmux demo --stop` deletes it. It uses no LLM or real agents.

**LLM:** through an OpenAI-compatible API. Local (Ollama, LM Studio, vLLM) or in the cloud (OpenAI, OpenRouter) with `key_env`. **In the cloud, the redacted pane content leaves the machine:** it is opt-in, a warning appears in the log at startup and the status marks `cloud: true`.

## 4. Decisions taken (2026-12-24)

1. Amber for a finished turn → **rule A** (only if the instruction was yours or of unknown origin).
2. Roles → **optional and explicit**, with tmux `@mool-role`; never inferred.
3. Amber duration → **1 h**, configurable (`review_expires_minutes`).
4. Opening the popover on the web → **counts as seen**.
5. Automatic indications → **always in the history** (with their chip); they only stop painting amber.
6. Default profile → **there are no profiles**: the default is rule A and profiles are configuration examples.
7. Permission phrases → **TOML pattern registry** per agent, extensible by the user.
8. Question to the user at the end of the turn → **red**, with cheap rules; the LLM would only confirm doubtful cases (pending).
