# Proposal: the tmux observer's traffic light

Español: [tmux-traffic-light.es.md](tmux-traffic-light.es.md)

> Status: **Decided 2026-12-24: Model B**, complete, with the fixes from Model A; implemented in `hub/tmux/attention.py`. The LLM no longer has a say on colour. This document remains as a record of the decision; the current reference is `docs/TMUX.md`.
> Measurement: a 45 min trace on a real machine (74 panes: 25 Claude Code, 19 OpenCode and the rest shells, monitors and logs), one sweep every ~5.7 s, 441 sweeps. The trace keeps **only** states, colours, flags and ages per pane; no screen text.

## 1. How it works today (one page)

Each sweep (every 5 s locally) looks at each pane's tail and assigns it a **state** with the first rule that matches:

| # | Condition | State | Colour |
|---|---|---|---|
| 1 | tmux says the process died | `MUERTO` | red |
| 2 | in the last 15 lines there is "Allow / Do you want to / (y/n)…" | `ESPERA` | red |
| 3 | it is a shell and in the last 6 lines there is an error | `ERROR` | red |
| 4 | there is "esc (to) interrupt" and the screen changed < 10 min ago | `ACTIVO` | green |
| 5 | same as 4, but unchanged for ≥ 10 min | `TRABADO` | red |
| 6 | it is an agent and the screen changed < 2 h ago | `QUIETO` | amber (`terminó, espera instrucción`) |
| 7 | it is not a shell or agent: < 10 min without changes → green, ≥ 10 min → amber | `QUIETO` | green/amber |
| 8 | the rest | `QUIETO` | grey |

"The screen changed" is a fingerprint (hash) of the capture. The **first time** a pane is seen, its "last change" is taken from its **window's** activity in tmux.

Qwen proposes a colour together with the phrase. It is used if it describes the current screen. It can raise or lower the programmatic colour, except turning off a programmatic red.

The **tab** takes the worst colour of its panes: red > amber > green > grey.

## 2. What was measured

| Measure | Result |
|---|---|
| Panes that went through amber at least once | 40 of 74 |
| Samples per colour (final) | amber 15,805 · grey 11,464 · green 3,156 · red 2,209 |
| Screen changes that are **only** spinner, clock or counters | **49 %** (1,805 of 3,719) |
| Claude: the registry says *busy* → the pane is green | **100 %** (454 of 455) |
| Claude: the registry says *shell* (Claude running a command, i.e. working) → the pane is green | **1 %** (23 of 2,605; 99 % come out **amber**) in 7 different panes |
| Claude: the registry says *idle* and its last event is > 2 h old → the pane is still **amber** | **72 %** of those samples (5,733 of 7,938) |
| OpenCode (folders with a single pane, no mixed sessions) with an event in the last minute → amber instead of green | ~13 % |
| OpenCode: gaps between "working" stretches | n = 10, median **57 s**; 5 < 60 s, 7 < 2 min |
| OpenCode: from the session's first event to green | median 1 s, max 91 s |
| Origin of reds | **Qwen 1,762** (4 panes) vs programmatic 447 (3 panes: 441 are **one** old error at the end of a shell that never goes away, 6 are permissions) |
| Flicker (colour changes per pane and hour) | mean 2.6 (Claude), 2.5 (OpenCode); max 21 |
| Amber while the pane is **in view** (pane and window active, session attached) | 425 of 15,805 samples |

The delay of Claude when starting or finishing work could not be measured: during the 45 min no Claude went from *idle* to *busy*. There were only back-and-forth transitions *busy* ↔ *shell*.

### What explains what is seen on the page

1. **"They turn amber when they should be green."**
   - Claude, while running a command, does not show "esc to interrupt" and falls to rule 6: amber.
   - OpenCode loses the marker between one step and the next, for about 60 s.
2. **"They take long to go back to grey / stay amber."** The first time a pane is seen, its "last change" is taken from its **window's** activity. If another pane in the window is working, a quiet agent idle for days stays amber for 2 hours, and it happens again on every restart.
3. **"Tabs in red with things working."**
   - Red is "worst wins".
   - 8 out of 10 reds are put by Qwen on quiet panes.
   - An old error at the end of a shell stays red forever.
4. **`Cambió hace X` lies**: half of screen changes are the spinner or a clock.

## 3. Possible models

### Model A — Targeted fixes to today's rules

- The fingerprint ignores spinners, clocks, stopwatches ("7m 47s") and token counters.
- The first time a pane is seen, "last change" = unknown; it is not taken from the window's activity.
- Claude: the registry status (*busy* and *shell* = working; *idle* = idle) prevails over the screen.
- Qwen can raise up to **amber**, never to red.
- An error at the end of a shell is red for 10 min and then becomes amber (`terminó con error`).
- The tab still uses "worst wins".

**Pro:** little code and easy to explain.
**Con:** does not fix OpenCode's flicker or the red tab with work inside, and thresholds remain fixed.

### Model B — Two axes: activity and attention (recommended)

Each pane has two separate data points:
- **Activity**: `trabajando` / `quieto` / `muerto`.
- **Attention**: `te_necesita` / `para_revisar` / `nada`.

The colour comes from combining them and the tab shows the two separately.

- **Activity**, with signals in authority order:
  1. Claude's registry (*busy* or *shell* = `trabajando`);
  2. the last moolmesh event of the mapped session (< 1 long sweep = `trabajando`);
  3. the screen with normalized fingerprint and the "esc interrupt" marker.

  With **hysteresis**: entering `trabajando` is immediate; leaving asks for no activity during `salida_verde` (with the floor the data gives, about 2 min).
- **Attention**:
  - *`te_necesita`* (red): permission or question, dead process, stuck, recent error. Only by rules, not by Qwen.
  - *`para_revisar`* (amber): finished working, because the transition was seen, or Qwen marks it, and **you have not looked at it yet**.
  - *`nada`*.
- **`visto`**: an amber turns grey when the pane was in view (pane and window active, session attached and the client with activity) after it finished.
- **Pane colour**: red if it needs you (`te_necesita`); otherwise green if it works; otherwise amber if it is for review; otherwise grey.

**Pro:**
- Attacks the four causes.
- Red means "needs you" again.
- The tab can say `trabajando` and `1 te necesita` at the same time.

**Con:** more state per pane (the moment it finished, whether it was seen), a bit more code and documentation.

### Model C — Activity as a rate

Continuous activity score: real screen changes and moolmesh events in a sliding window (e.g. 3 min), with thresholds for green, amber and grey.

**Pro:** smooth, no flicker.
**Con:**
- Hard to explain ("why is it amber?").
- Mixes activity with attention.
- A pending permission with a quiet screen looks like `nada`.

## 4. Recommendation

**Model B, with the fixes from Model A included**: normalized fingerprint, no window activity on first sight, Claude's registry as authority, and Qwen limited to amber.

All times are expressed in **sweeps**, with an absolute floor. Thus, if the refresh interval changes, the behaviour rescales by itself.

### Proposed parameters (S = local sweep interval, today 5 s)

| Parameter | Value | With S = 5 s | Why |
|---|---|---|---|
| `salida_verde` (no activity to stop working) | max(24·S, 120 s) | 120 s | 7 of 10 OpenCode gaps last < 2 min |
| `entrada_color` (how long a non-red condition is held to change colour) | max(2·S, 10 s) | 10 s | avoids one-sweep flicker |
| `trabado` (work marker without real changes or events) | max(120·S, 10 min) | 10 min | same as today, but with normalized fingerprint |
| `error_rojo` (an error at the end stays red) | max(120·S, 10 min) | 10 min | afterwards it becomes `para_revisar` |
| `revisar_vence` (an unseen amber turns grey by itself) | 8 h | 8 h | do not lose a `terminó` from the night |
| Qwen can set | amber at most | — | 8 of 10 reds were its |
| Activity signal priority | Claude registry > moolmesh events > screen | — | the registry matches *busy* 100 % |

## 5. Tab colour

In this model **red = needs you** (`te_necesita`). It does not mean "active".

**Proposal:**
- The tab's colour dot shows its **activity**: green if any pane works; otherwise amber if any is `para_revisar`; otherwise grey.
- **Attention** goes separately, as badges with a number: `🔴 1` (`te_necesita`) and `🟡 2` (`para_revisar`). The card border turns red only if something needs you.
- Below the title, a **dot strip**, one dot per pane, in tmux order, with its colour. Thus you can see at a glance which pane it is.

**Alternatives:**
- Only the dot strip, without tab colour. It is more neutral, but the general state is harder to read.
- Keep "worst wins" with red limited to `te_necesita`. It is simpler, but hides that work is in progress.

## 6. What would change in the UI

- **Pane:** a colour dot with two possible meanings: activity, or attention if there is any. The reason, in words: `trabajando`, `te necesita: pide permiso`, `para revisar: terminó hace 3 min`.
- **Tab:** activity dot, 🔴/🟡 badges with a number and the dot strip.
- **Top counters:** `te necesitan`, `para revisar`, `trabajando` and `quietos`.
- **Live panel:** events become those of the two axes: `empezó a trabajar`, `terminó`, `te necesita`, `visto`.
- **`Cambió hace X`:** now uses the normalized fingerprint and, if there is a mapped session, the last moolmesh event (`último evento hace X`).

## 7. Risks and open questions

- **`visto`** depends on tmux having an attached client. If you look from the web and not from the terminal, there is no `visto`. Option: a `marcar visto` button on the page.
- **Claude's registry** only exists for local Claude. For other agents, activity depends on the "probable" mapping and on the screen.
- **Should Qwen have a say on colour?** With Model B, its role can remain only in the phrase and the category.
