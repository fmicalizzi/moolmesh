"""Tmux observer service: sweeps, signals, LLM phrases and the API document."""
from __future__ import annotations

import copy
import re
import socket
import threading
import time
from pathlib import Path

from hub.log import get
from hub.tmux.agents import (last_event_times, last_messages,
                             load_claude_sessions, map_other_agents,
                             last_agent_turns, session_counts,
                             user_messages_since)
from hub.tmux import question as question_mod
from hub.tmux.category import categorize
from hub.tmux.model import (CAT_OTHER, CAT_SHELL_IDLE, CATEGORIES, LIGHT_GREY,
                            LIGHT_RED, STATE_ACTIVE, PaneRaw, PaneView, Phrase,
                            Signals, api_document, mask_visible_names,
                            served_window_key, severity)
from hub.tmux.redact import redact
from hub.tmux.signals import SignalTracker, load_denylist
from hub.tmux.summary import (SUMMARY_BULLET_LIMIT, SUMMARY_FULL_LIMIT,
                              SUMMARY_LIMIT, SUMMARY_MAX_BULLETS, cut_words,
                              fallback_summary as _fallback_summary,
                              state_label)

log = get("tmux.service")

# Seconds before a pane whose phrase request failed is asked again.
RETRY_AFTER = 60.0
# Minimum seconds between two phrase feed events for the same pane.
PHRASE_FEED_MIN_INTERVAL = 150.0
TYPING_FEED_TEXT = "tú escribiendo"
INDICATION_COLLAPSE_WINDOW = 10.0
INDICATION_TYPING_WINDOW = 30.0
INDICATION_FALLBACK_SWEEPS = 2
INDICATION_MATCH_WINDOW = 20.0
INDICATION_TEXT_MAX = 80
_HOUR_RE = re.compile(r"\b\d{1,2}:\d{2}\b")
# Cache TTLs for the likely agent mapping and the sessions' newest event.
PROBABLE_TTL = 60.0
EVENT_TIMES_TTL = 15.0

# Lazy modules (the LLM layer may not exist in every build); tests can inject
# fakes by assigning these module attributes.
context = None
llm = None
scheduler = None
attention = None


def _context_module():
    global context
    if context is None:
        from hub.tmux import context as _context
        context = _context
    return context


def _llm_module():
    global llm
    if llm is None:
        from hub.tmux import llm as _llm
        llm = _llm
    return llm


def _scheduler_module():
    global scheduler
    if scheduler is None:
        from hub.tmux import scheduler as _scheduler
        scheduler = _scheduler
    return scheduler


def _attention_module():
    global attention
    if attention is None:
        from hub.tmux import attention as _attention
        attention = _attention
    return attention


def _events_db_path() -> Path:
    return Path.home() / ".moolmesh" / "events.db"


def window_mute_key(host: str, session: str, window_name: str,
                    hide_project_names: bool = False) -> str:
    if hide_project_names:
        return served_window_key(host, session, window_name, True)
    return f"{host}:{session}:{window_name}"


def mute_key(raw: PaneRaw) -> str:
    return window_mute_key(raw.host, raw.session, raw.window_name)


def _norm_phrase(text: str) -> str:
    cleaned = _HOUR_RE.sub("HH:MM", str(text or ""))
    return " ".join(cleaned.split())


def is_valid_mute_key(key: str) -> bool:
    if not isinstance(key, str) or not key or key != key.strip():
        return False
    parts = key.split(":", 2)
    if len(parts) != 3 or not all(part.strip() for part in parts):
        return False
    host, session, window = parts
    if any(ch.isspace() for ch in host) or any(ch.isspace() for ch in session):
        return False
    if any(part.startswith(("@", "%")) for part in (host, session, window)):
        return False
    return True


def _valid_scope_part(part) -> bool:
    if not isinstance(part, str) or not part or part != part.strip():
        return False
    if ":" in part or any(ch.isspace() for ch in part):
        return False
    return not part.startswith(("@", "%"))


def order_scope(host: str, session: str) -> str | None:
    if _valid_scope_part(host) and _valid_scope_part(session):
        return f"{host}:{session}"
    return None


def _minutes(seconds: float) -> int:
    return max(1, int(max(0.0, seconds) // 60))


def _category_signature(raw: PaneRaw) -> str:
    command = (raw.command or "").strip()
    raw_procs = getattr(raw, "procs", []) or []
    if isinstance(raw_procs, str):
        raw_procs = [raw_procs]
    procs = [str(p).strip() for p in raw_procs if str(p).strip()]
    if not procs:
        return command
    return command + "|" + ",".join(sorted(set(procs)))


def _programmatic_category(raw: PaneRaw) -> str:
    return categorize(raw.command, getattr(raw, "procs", []), raw.title)


def _span_parts(span) -> tuple[float | None, float | None]:
    if span is None:
        return None, None
    if isinstance(span, dict):
        started = span.get("active_since", span.get("started_at", span.get("start")))
        lasted = span.get("last_duration", span.get("last", span.get("duration")))
        return started, lasted
    if isinstance(span, (tuple, list)):
        if len(span) >= 2:
            return span[0], span[1]
        if len(span) == 1:
            return span[0], None
        return None, None
    if isinstance(span, (int, float)):
        return float(span), None
    started = getattr(span, "active_since", getattr(span, "started_at", None))
    lasted = getattr(span, "last_duration", getattr(span, "duration", None))
    return started, lasted


def view_privacy_terms(config) -> tuple[list[str], list[str]]:
    """(terms the /tmux view hides, the shared denylist).

    ``[tmux] privacy``: ``shared`` (default) hides the shared denylist,
    ``own`` hides ``privacy_terms`` plus ``privacy_file``, ``off`` hides
    nothing. The view's list decides what reaches the LLM for /tmux phrases
    (screen and session messages alike); the shared list is returned too for
    callers outside the view (the MCP overview keeps applying it).
    """
    shared_path = getattr(config, "tmux_denylist_file", "")
    shared = load_denylist(Path(shared_path).expanduser()) if shared_path else []
    mode = str(getattr(config, "tmux_privacy", "shared") or "shared").lower()
    if mode == "off":
        return [], shared
    if mode == "own":
        own = [str(t) for t in getattr(config, "tmux_privacy_terms", []) or []
               if str(t).strip()]
        own_path = getattr(config, "tmux_privacy_file", "")
        if own_path:
            own += load_denylist(Path(own_path).expanduser())
        return own, shared
    return list(shared), shared


def private_phrase(raw: PaneRaw, sig: Signals, now: float, span=None,
                   counts: tuple[int, int] | None = None) -> str:
    """Metadata-only phrase for a private pane (never screen content)."""
    started, lasted = _span_parts(span)
    if sig.agent is not None and sig.agent.provider == "claude":
        name = "Claude"
    else:
        name = (raw.command or "").strip() or "pane"
    quiet_min = _minutes(now - (sig.changed_at or now))
    if sig.state == STATE_ACTIVE:
        start = started if started is not None else now
        text = (f"{name} trabajando hace {_minutes(now - start)} min "
                "(contenido oculto por privacidad)")
    elif lasted is not None:
        text = (f"{name} trabajó {_minutes(lasted)} min, quieto hace "
                f"{quiet_min} min (contenido oculto por privacidad)")
    else:
        text = (f"{name} quieto hace {quiet_min} min "
                "(contenido oculto por privacidad)")
    if sig.agent is not None and counts and any(counts):
        text += f" · {int(counts[0])} mensajes, {int(counts[1])} herramientas"
    return text


class TmuxService:
    """In-memory tmux observer backed by a :class:`TmuxStore`."""

    def __init__(self, config, store=None, *, local_host=None, collector=None,
                 llm_client=None, clock=time.time):
        from hub.tmux import collector as collector_module
        from hub.tmux.store import TmuxStore

        self.config = config
        self._clock = clock
        self.local_host = local_host or socket.gethostname()
        self.store = store if store is not None else TmuxStore()
        self.collector = collector if collector is not None else collector_module
        if llm_client is not None:
            self.llm_client = llm_client
        elif getattr(config, "tmux_llm_servers", None):
            llm_mod = _llm_module()
            servers = [llm_mod.LLMServer(**server)
                       for server in config.tmux_llm_servers]
            self.llm_client = llm_mod.QwenClient(
                servers, max_per_server=getattr(config, "tmux_max_per_server", 2))
        else:
            self.llm_client = None
        terms, self._global_terms = view_privacy_terms(config)
        self.tracker = SignalTracker(
            hide_project_names=config.hide_project_names, denylist=terms,
            clock=clock, local_hosts={self.local_host},
            privacy_match=getattr(config, "tmux_privacy_match",
                                  "substring"))
        att_mod = _attention_module()
        self._attention_tracker = att_mod.AttentionTracker(
            att_mod.Params.for_sweep(
                getattr(config, "tmux_local_interval", 5.0),
                review_expires=60.0 * float(
                    getattr(config, "tmux_review_expires_minutes", 60) or 60)))
        if hasattr(self.store, "load_reviews"):
            self._attention_tracker.restore_reviews(self.store.load_reviews())
        self._saved_reviews: dict[str, float] | None = None
        # Origin of the last instruction per pane ("tuya" / "automática"), for rule A.
        self._last_origin: dict[str, str] = {}
        # Agents whose last message asks the user something (key -> moment).
        self._questions: dict[str, float] = {}
        self._session_questions: dict[str, float] = {}
        self._question_sessions: set[str] = set()
        self._questions_at: float | None = None
        self._lock = threading.RLock()
        self._raws: dict[str, PaneRaw] = {}
        self._signals: dict[str, Signals] = {}
        self._attention: dict[str, object] = {}
        self._seen: dict[str, float] = {}
        if hasattr(self.store, "load_seen"):
            self._seen = dict(self.store.load_seen())
        self._hosts: dict[str, object] = {}
        self._agents: dict = {}
        self._probable: dict = {}
        self._probable_at: float | None = None
        self._probable_key: tuple = ()
        self._event_times: dict[str, float | None] = {}
        self._event_times_at: float | None = None
        self._phrases: dict[str, Phrase] = self.store.load_phrases()
        self._feed_phrase_norm: dict[str, str] = {
            key: _norm_phrase(phrase.text)
            for key, phrase in self._phrases.items() if phrase.text}
        self._feed_phrase_at: dict[str, float] = {}
        load_phrase_times = getattr(self.store, "load_feed_phrase_times", None)
        if load_phrase_times is not None:
            self._feed_phrase_at = dict(load_phrase_times() or {})
        self._typing_prev: dict[str, bool] = {}
        self._user_msg_cursor: dict[str, float] = {}
        self._db_msg_times: dict[str, list[float]] = {}
        self._input_sent: dict[str, float] = {}
        self._fallback_pending: dict[str, dict] = {}
        self._llm_categories: dict[str, tuple[str, str]] = {}
        for key, phrase in self._phrases.items():
            category = getattr(phrase, "llm_category", "")
            signature = getattr(phrase, "llm_category_cmd", "")
            if category in CATEGORIES and signature:
                self._llm_categories[key] = (category, signature)
        self._summaries: dict[str, Phrase] = self.store.load_summaries()
        self._summary_dirty: dict[str, float] = {}
        self._summary_last: dict[str, float] = {
            key: float(phrase.generated_at)
            for key, phrase in self._summaries.items()
            if getattr(phrase, "generated_at", 0)}
        self._summary_recent: list[float] = []
        self._summary_semaphore = threading.BoundedSemaphore(max(
            1, int(getattr(config, "tmux_summary_max_concurrent", 2) or 2)))
        # Windows whose regeneration is running now (never started twice).
        self._summary_inflight: set[str] = set()
        # Windows whose last attempt failed at the LLM (still pending), and
        # the ones that already used their single automatic retry.
        self._summary_failed: set[str] = set()
        self._summary_retried: set[str] = set()
        self._summary_threads: list[threading.Thread] = []
        # In the service loop (start()) summaries run in background threads
        # and the phrase loop never waits for them; direct calls to
        # refresh_phrases() (tests, one-shot use) wait for the ones they
        # launched.
        self._summary_background = False
        self._queue = 0
        self._scheduler = None
        self._retry_after: dict[str, float] = {}
        self._active_since: dict[str, float] = {}
        self._last_active: dict[str, float] = {}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_prune = 0.0

    def sweep_local(self) -> None:
        status, panes = self.collector.collect_local(
            self.local_host, self.config.tmux_capture_lines)
        agents = load_claude_sessions(Path.home() / ".claude" / "sessions")
        self._apply_sweep(self.local_host, status, panes, agents)

    def sweep_remote(self, host: str) -> None:
        status, panes = self.collector.collect_remote(
            host, self.config.tmux_capture_lines, self.config.tmux_ssh_options)
        self._apply_sweep(host, status, panes, None)

    def _apply_sweep(self, host, status, panes, agents) -> None:
        now = self._clock()
        muted = self.muted_keys()
        with self._lock:
            if agents is not None:
                self._agents = dict(agents)
            remaining = {k: r for k, r in self._raws.items() if r.host != host}
            for pane in panes:
                remaining[pane.key] = pane
            self._raws = remaining
            signals = self.tracker.update(list(remaining.values()), self._agents)
            if agents is not None and host == self.local_host:
                exact = dict(agents)
                others = [p for p in panes if p.pane_id not in exact]
                key = tuple(sorted((p.pane_id, p.command, p.path)
                                   for p in others))
                if (self._probable_at is None or key != self._probable_key
                        or now - self._probable_at >= PROBABLE_TTL):
                    changed = {
                        p.pane_id: signals[p.key].changed_at
                        for p in others if p.key in signals}
                    self._probable = map_other_agents(
                        others, _events_db_path(), now, changed)
                    self._probable_key = key
                    self._probable_at = now
                merged = {**self._probable, **exact}
                self._refresh_event_times(merged, now)
                self._refresh_questions(merged, now)
                self._agents = merged
                for pane in panes:
                    if pane.key in signals:
                        signals[pane.key].agent = merged.get(pane.pane_id)
            for raw in remaining.values():
                if raw.host != self.local_host and raw.key in signals:
                    signals[raw.key].agent = None
            self._apply_categories(remaining, signals)
            auto_seen = self._update_attention_locked(remaining, signals, now)
            typing_events = self._collect_typing_events_locked(
                remaining, signals, now)
            indication_events = self._collect_indication_events_locked(
                remaining, signals, now, muted)
            self._signals = signals
            self._track_active(signals, now)
            self._hosts[host] = status
            host_panes = [(pane, signals[pane.key]) for pane in panes
                          if pane.key in signals]
        for key, finished_at in auto_seen.items():
            self.store.mark_seen(key, finished_at, "tmux", now)
        add_feed = getattr(self.store, "add_feed_event", None)
        if add_feed is not None:
            for event in typing_events:
                if event[4] not in muted:
                    add_feed(*event)
        save_indication = getattr(self.store, "save_indication_event", None)
        for event in indication_events:
            ts, key, _kind, text, window_key, category, tmux_id = event
            if window_key in muted:
                continue
            if save_indication is not None:
                save_indication(key, ts, text, window_key, category, tmux_id,
                                collapse_window=INDICATION_COLLAPSE_WINDOW)
            elif add_feed is not None:
                add_feed(ts, key, "indicacion", text, window_key, category,
                         tmux_id)
        self.store.save_sweep([status], host_panes, now)

    def _indication_text(self, raw: PaneRaw, sig: Signals, origin: str,
                         message_text: str | None) -> str:
        prefix = f"📨 recibió indicación ({origin})"
        if message_text is None or sig.private:
            return prefix
        one_line = " ".join(str(message_text).split())
        if not one_line:
            return prefix
        masked = self._phrase_feed_text(raw, one_line)
        snippet = masked[:INDICATION_TEXT_MAX]
        if not snippet:
            return prefix
        return f"{prefix}: {snippet}"

    def _indication_origin(self, att, target_ts: float) -> str:
        last_typing = getattr(att, "last_typing_at", None) if att is not None else None
        if last_typing is not None:
            try:
                if abs(float(target_ts) - float(last_typing)) <= INDICATION_TYPING_WINDOW:
                    return "tuya"
            except (TypeError, ValueError):
                pass
        return "automática"

    @staticmethod
    def _human_user_text(row: dict) -> str:
        if str(row.get("tool_name") or "").strip():
            return ""
        text = str(row.get("full_text") or row.get("summary") or "").strip()
        if not text or text.startswith("<"):
            return ""
        if text == "[empty user message]":
            return ""
        if text.lower().startswith(("tool_result", "[tool_result")):
            return ""
        return text

    def _has_db_message_near(self, key: str, ts: float) -> bool:
        for msg_ts in self._db_msg_times.get(key, []):
            if abs(float(msg_ts) - float(ts)) <= INDICATION_MATCH_WINDOW:
                return True
        return False

    def _collect_indication_events_locked(
            self, raws: dict[str, PaneRaw], signals: dict[str, Signals],
            now: float, muted: set[str]) -> list[tuple]:
        events: list[tuple] = []
        panes_by_session: dict[str, list[tuple[PaneRaw, Signals]]] = {}
        for raw in raws.values():
            sig = signals.get(raw.key)
            if sig is None or sig.agent is None or not sig.agent.session_id:
                continue
            panes_by_session.setdefault(sig.agent.session_id, []).append(
                (raw, sig))
        if panes_by_session:
            for session_id, panes in panes_by_session.items():
                if session_id in self._user_msg_cursor:
                    continue
                last = None
                for _raw, sig in panes:
                    ts = (sig.agent.last_event_at
                          if sig.agent is not None else None)
                    if ts is not None:
                        last = float(ts) if last is None else max(last, float(ts))
                self._user_msg_cursor[session_id] = last if last is not None else 0.0
            session_ids = sorted(panes_by_session)
            min_cursor = min(self._user_msg_cursor[sid] for sid in session_ids)
            rows = user_messages_since(
                session_ids, _events_db_path(), min_cursor)
            by_session: dict[str, list[dict]] = {}
            max_seen: dict[str, float] = {}
            for row in rows:
                sid = str(row.get("session_id") or "")
                if sid not in self._user_msg_cursor:
                    continue
                ts = float(row["ts"])
                max_seen[sid] = max(max_seen.get(sid, self._user_msg_cursor[sid]),
                                    ts)
                if ts > self._user_msg_cursor[sid]:
                    by_session.setdefault(sid, []).append(row)
            for sid, ts in max_seen.items():
                if ts > self._user_msg_cursor.get(sid, 0.0):
                    self._user_msg_cursor[sid] = ts
            for sid, session_rows in by_session.items():
                session_rows.sort(key=lambda row: (row["ts"], row.get("id", 0)))
                for raw, sig in panes_by_session[sid]:
                    key = raw.key
                    att = self._attention.get(key)
                    window_key = mute_key(raw)
                    tmux_id = f"{raw.window_index}.{raw.pane_index}"
                    for row in session_rows:
                        msg_text = self._human_user_text(row)
                        if not msg_text:
                            continue
                        msg_ts = float(row["ts"])
                        times = self._db_msg_times.setdefault(key, [])
                        times.append(msg_ts)
                        if len(times) > 20:
                            del times[:-20]
                        origin = self._indication_origin(att, msg_ts)
                        self._last_origin[key] = origin
                        if window_key in muted:
                            continue
                        text = self._indication_text(raw, sig, origin, msg_text)
                        events.append((msg_ts, key, "indicacion", text,
                                       window_key, sig.category, tmux_id))

        just_created: set[str] = set()
        for raw in raws.values():
            key = raw.key
            sig = signals.get(key)
            if sig is None:
                continue
            att = self._attention.get(key)
            sent = getattr(att, "input_sent_at", None) if att is not None else None
            if sent is not None:
                try:
                    sent_val = float(sent)
                except (TypeError, ValueError):
                    sent_val = None
                if sent_val is not None:
                    prev = self._input_sent.get(key)
                    if prev is None or abs(sent_val - prev) > 1e-6:
                        self._input_sent[key] = sent_val
                        if mute_key(raw) not in muted:
                            self._fallback_pending[key] = {
                                "sent_at": sent_val,
                                "left": INDICATION_FALLBACK_SWEEPS,
                                "typing_at": getattr(att, "last_typing_at", None),
                            }
                            just_created.add(key)
                        else:
                            self._fallback_pending.pop(key, None)
        for raw in raws.values():
            key = raw.key
            pending = self._fallback_pending.get(key)
            if pending is None:
                continue
            sig = signals.get(key)
            if sig is None:
                self._fallback_pending.pop(key, None)
                continue
            if mute_key(raw) in muted:
                self._fallback_pending.pop(key, None)
                continue
            att = self._attention.get(key)
            sent_at = float(pending["sent_at"])
            if self._has_db_message_near(key, sent_at):
                self._fallback_pending.pop(key, None)
                continue
            activity = getattr(att, "activity", None) if att is not None else None
            if activity == "trabajando":
                last_typing = getattr(att, "last_typing_at", None) if att is not None else None
                if last_typing is None:
                    last_typing = pending.get("typing_at")
                origin = "tuya" if (
                    last_typing is not None
                    and abs(sent_at - float(last_typing)) <= INDICATION_TYPING_WINDOW
                ) else "automática"
                self._last_origin[key] = origin
                text = self._indication_text(raw, sig, origin, None)
                events.append((sent_at, key, "indicacion", text,
                               mute_key(raw), sig.category,
                               f"{raw.window_index}.{raw.pane_index}"))
                self._fallback_pending.pop(key, None)
            elif key not in just_created:
                pending["left"] = int(pending.get("left", 0)) - 1
                if pending["left"] <= 0:
                    self._fallback_pending.pop(key, None)
        for key in [k for k in self._fallback_pending if k not in raws]:
            self._fallback_pending.pop(key, None)
        for key in [k for k in self._input_sent if k not in raws]:
            self._input_sent.pop(key, None)
        return events

    def _collect_typing_events_locked(
            self, raws: dict[str, PaneRaw], signals: dict[str, Signals],
            now: float) -> list[tuple]:
        events: list[tuple] = []
        for raw in raws.values():
            key = raw.key
            att = self._attention.get(key)
            typing = bool(getattr(att, "typing", False)) if att is not None else False
            was = self._typing_prev.get(key, False)
            if typing and not was:
                sig = signals.get(key)
                events.append((
                    now, key, "escribiendo", TYPING_FEED_TEXT, mute_key(raw),
                    sig.category if sig is not None else "",
                    f"{raw.window_index}.{raw.pane_index}"))
            self._typing_prev[key] = typing
        for key in [k for k in self._typing_prev if k not in raws]:
            self._typing_prev.pop(key, None)
        return events

    def _update_attention_locked(self, raws: dict[str, PaneRaw],
                                 signals: dict[str, Signals],
                                 now: float) -> dict[str, float]:
        items = [(raw, signals[raw.key]) for raw in raws.values()
                 if raw.key in signals]
        old_lights = {
            raw.key: (getattr(self._attention.get(raw.key), "light", None)
                      if self._attention.get(raw.key) is not None else None)
            for raw, _sig in items}
        self._attention = self._attention_tracker.update(
            items, now, self._seen, self._last_origin, self._questions)
        pending_fn = getattr(self._attention_tracker, "pending_reviews", None)
        pending = dict(pending_fn() or {}) if pending_fn is not None else {}
        if pending != self._saved_reviews and hasattr(self.store, "save_reviews"):
            # Only this host's sweep reaches here with every pane; saving the
            # whole set keeps the table equal to what is pending now.
            self.store.save_reviews(pending)
            self._saved_reviews = pending
        drain = getattr(self._attention_tracker, "drain_auto_seen", None)
        auto_seen = drain() if drain is not None else {}
        auto_seen = dict(auto_seen or {})
        for key, finished_at in auto_seen.items():
            self._seen[key] = max(self._seen.get(key, 0.0),
                                  float(finished_at))
        for raw, sig in items:
            att = self._attention.get(raw.key)
            new_light = getattr(att, "light", LIGHT_GREY) if att else LIGHT_GREY
            sig.light = new_light
            if new_light != old_lights.get(raw.key):
                win_key = f"{raw.host}/{raw.session}/{raw.window_id}"
                self._mark_summary_dirty_locked(win_key, now)
        return auto_seen

    def _apply_categories(self, raws: dict[str, PaneRaw],
                          signals: dict[str, Signals]) -> None:
        for key, sig in signals.items():
            raw = raws.get(key)
            if raw is None:
                continue
            sig.category = _programmatic_category(raw)
            cached = self._llm_categories.get(key)
            if cached is None:
                continue
            category, signature = cached
            if category in CATEGORIES and signature == _category_signature(raw):
                sig.category = category
            else:
                self._llm_categories.pop(key, None)
                self._clear_stored_category(key)

    def _clear_stored_category(self, key: str) -> None:
        clear = getattr(self.store, "clear_llm_category", None)
        if clear is not None:
            clear(key)

    def _refresh_questions(self, links: dict, now: float) -> None:
        """Which mapped agents ended their turn asking the user something
        (``hub.tmux.question``); cached like the event times."""
        session_ids = sorted({link.session_id for link in links.values()
                              if link.session_id})
        if (self._questions_at is None
                or now - self._questions_at >= EVENT_TIMES_TTL
                or set(session_ids) != self._question_sessions):
            turns = last_agent_turns(session_ids, _events_db_path())
            rules = question_mod.registry_rules()
            self._session_questions = {
                sid: when for sid, (when, text) in turns.items()
                if question_mod.classify(text, rules) is not None}
            self._questions_at = now
            self._question_sessions = set(session_ids)
        self._questions = {}
        for pane_id, link in links.items():
            when = self._session_questions.get(link.session_id)
            if when is not None:
                key = next((r.key for r in self._raws.values()
                            if r.pane_id == pane_id and r.host == self.local_host),
                           None)
                if key is not None:
                    self._questions[key] = when

    def _refresh_event_times(self, links: dict, now: float) -> None:
        session_ids = sorted({link.session_id for link in links.values()
                              if link.session_id})
        if (self._event_times_at is None
                or now - self._event_times_at >= EVENT_TIMES_TTL):
            found = last_event_times(session_ids, _events_db_path())
            self._event_times = {sid: found.get(sid) for sid in session_ids}
            self._event_times_at = now
        for link in links.values():
            link.last_event_at = self._event_times.get(link.session_id)

    def _track_active(self, signals: dict[str, Signals], now: float) -> None:
        for key, sig in signals.items():
            if sig.state == STATE_ACTIVE:
                self._active_since.setdefault(key, now)
            else:
                started = self._active_since.pop(key, None)
                if started is not None:
                    self._last_active[key] = max(0.0, now - started)
        for key in [k for k in self._active_since if k not in signals]:
            self._active_since.pop(key, None)
        for key in [k for k in self._last_active if k not in signals]:
            self._last_active.pop(key, None)

    def _refresh_attention(self, now: float) -> None:
        with self._lock:
            raws = dict(self._raws)
            signals = dict(self._signals)
            auto_seen = self._update_attention_locked(raws, signals, now)
        for key, finished_at in auto_seen.items():
            self.store.mark_seen(key, finished_at, "tmux", now)

    def mark_seen(self, keys: list[str], now: float | None = None) -> int:
        """Mark the current finished_at of each pane as seen (source web)."""
        moment = self._clock() if now is None else float(now)
        updates: list[tuple[str, float]] = []
        with self._lock:
            for key in dict.fromkeys(keys or []):
                if not isinstance(key, str):
                    continue
                att = self._attention.get(key)
                finished = (getattr(att, "finished_at", None)
                            if att is not None else None)
                if finished is None or getattr(att, "seen", False):
                    continue
                updates.append((key, float(finished)))
                self._seen[key] = max(self._seen.get(key, 0.0),
                                      float(finished))
        for key, finished in updates:
            self.store.mark_seen(key, finished, "web", moment)
        if updates:
            self._refresh_attention(moment)
            with self._lock:
                hosts = list(self._hosts.values())
                raws = dict(self._raws)
                signals = dict(self._signals)
            pairs = [(raw, signals[raw.key]) for raw in raws.values()
                     if raw.key in signals]
            if hosts:
                self.store.save_sweep(hosts, pairs, moment)
        return len(updates)

    def resolve_window_key(self, served: str) -> str | None:
        """Resolve a served window key (possibly masked) to the real one."""
        if not is_valid_mute_key(served):
            return None
        candidates: set[str] = set(
            getattr(self.config, "tmux_muted", []) or [])
        with self._lock:
            raws = list(self._raws.values())
        for raw in raws:
            candidates.add(mute_key(raw))
        load_muted = getattr(self.store, "load_muted", None)
        if load_muted is not None:
            candidates |= set(load_muted() or ())
        load_orders = getattr(self.store, "load_orders", None)
        if load_orders is not None:
            for keys in (load_orders() or {}).values():
                candidates.update(keys or [])
        if served in candidates:
            return served
        for real in candidates:
            parts = real.split(":", 2)
            if len(parts) == 3 and served_window_key(
                    parts[0], parts[1], parts[2], True) == served:
                return real
        if served.split(":", 2)[2].startswith("#"):
            return None
        return served

    def mark_window_seen(self, window_key: str) -> int:
        """Mark as seen every pane of the window identified by mute_key."""
        real_key = self.resolve_window_key(window_key)
        if real_key is None:
            return 0
        with self._lock:
            keys = [key for key, raw in self._raws.items()
                    if mute_key(raw) == real_key]
        return self.mark_seen(keys)

    def set_muted(self, key: str, muted: bool) -> bool:
        """Persist the muted flag of a window key; False if invalid shape."""
        real_key = self.resolve_window_key(key)
        if real_key is None:
            return False
        self.store.set_muted(real_key, bool(muted), self._clock())
        return True

    def muted_keys(self) -> set[str]:
        """Muted window keys: configured [tmux] muted plus the store's."""
        muted = set(getattr(self.config, "tmux_muted", []) or [])
        load_muted = getattr(self.store, "load_muted", None)
        if load_muted is not None:
            muted |= set(load_muted() or ())
        return muted

    def set_order(self, host: str, session: str,
                  keys: list[str]) -> bool:
        """Validate and persist a session's window order, keeping old extras."""
        scope = order_scope(host, session)
        if scope is None:
            return False
        if not isinstance(keys, list) or len(keys) > 500:
            return False
        prefix = f"{scope}:"
        seen: set[str] = set()
        resolved_keys: list[str] = []
        for key in keys:
            if not isinstance(key, str):
                return False
            real = self.resolve_window_key(key)
            if real is None or real in seen:
                return False
            if not is_valid_mute_key(real) or not real.startswith(prefix):
                return False
            seen.add(real)
            resolved_keys.append(real)
        load_orders = getattr(self.store, "load_orders", None)
        previous = load_orders().get(scope, []) if load_orders else []
        result = list(resolved_keys)
        for old_key in previous:
            if old_key not in seen:
                seen.add(old_key)
                result.append(old_key)
        self.store.save_order(scope, result, self._clock())
        return True

    def reset_order(self, host: str, session: str) -> bool:
        scope = order_scope(host, session)
        if scope is None:
            return False
        self.store.clear_order(scope)
        return True

    def orders(self) -> dict[str, list[str]]:
        load_orders = getattr(self.store, "load_orders", None)
        return dict(load_orders() or {}) if load_orders else {}

    def _phrase_feed_text(self, raw: PaneRaw, text: str) -> str:
        out = redact(str(text or "").strip())
        if not out:
            return ""
        if getattr(self.config, "hide_project_names", False):
            folder = (raw.path.rstrip("/").rsplit("/", 1)[-1]
                      if raw.path else "")
            names = [folder, raw.window_name]
            with self._lock:
                raws = list(self._raws.values())
            for other in raws:
                names.append(other.window_name)
                if other.path:
                    names.append(other.path.rstrip("/").rsplit("/", 1)[-1])
            out = mask_visible_names(out, names, True)
            out = redact(out)
        return out

    def _record_phrase_event(self, key: str, raw: PaneRaw, sig: Signals | None,
                             text: str, now: float) -> None:
        masked = self._phrase_feed_text(raw, text)
        if not masked:
            return
        if mute_key(raw) in self.muted_keys():
            return
        norm = _norm_phrase(masked)
        if self._feed_phrase_norm.get(key) == norm:
            return
        self._feed_phrase_norm[key] = norm
        last_at = self._feed_phrase_at.get(key)
        if last_at is not None and now - last_at < PHRASE_FEED_MIN_INTERVAL:
            return
        add_feed = getattr(self.store, "add_feed_event", None)
        if add_feed is None:
            return
        add_feed(now, key, "frase", masked, mute_key(raw),
                 sig.category if sig is not None else "",
                 f"{raw.window_index}.{raw.pane_index}")
        self._feed_phrase_at[key] = now

    def refresh_phrases(self) -> None:
        now = self._clock()
        if self.llm_client is None:
            self._maybe_regenerate_summaries(self._clock())
            return
        with self._lock:
            raws = dict(self._raws)
            signals = dict(self._signals)
            phrases = dict(self._phrases)
            active_since = dict(self._active_since)
            last_active = dict(self._last_active)
            self_host = self.local_host
        items = []
        for key, sig in signals.items():
            if key not in raws:
                continue
            prev = phrases.get(key)
            is_new_red = (sig.light == LIGHT_RED
                          and (prev is None or prev.light != LIGHT_RED))
            items.append((key, sig.light, sig.content_hash, prev, is_new_red))
        if self._scheduler is None:
            sched = _scheduler_module()
            self._scheduler = sched.Scheduler(
                self.llm_client,
                max_per_server=getattr(self.config, "tmux_max_per_server", 2),
                jitter=2.0)
        # Back off a pane whose last request failed, so a down LLM is not
        # asked again on every 5-second pass. Muted windows never reach the
        # LLM (neither their panes' phrases nor the window summary).
        muted = self.muted_keys()
        planned = []
        for key in self._scheduler.plan(items):
            if self._retry_after.get(key, 0.0) > now:
                continue
            raw = raws.get(key)
            if raw is None or mute_key(raw) in muted:
                continue
            planned.append(key)
        self._queue = len(planned)

        jobs = {}
        for key in planned:
            raw = raws.get(key)
            sig = signals.get(key)
            if raw is None or sig is None:
                continue
            if sig.private:
                span = (active_since.get(key), last_active.get(key))
                counts = None
                if sig.agent is not None and raw.host == self_host:
                    counts = session_counts(sig.agent.session_id,
                                            _events_db_path())
                text = private_phrase(raw, sig, now, span, counts)
                jobs[key] = (
                    lambda t=now, txt=text, h=sig.content_hash: Phrase(
                        text=txt, light=None, generated_at=t,
                        content_hash=h))
                continue
            if sig.category == CAT_SHELL_IDLE:
                location = (sig.location or "").strip()
                text = f"shell · {location}" if location else "shell"
                jobs[key] = (
                    lambda t=now, txt=text, h=sig.content_hash: Phrase(
                        text=txt, light=None, generated_at=t,
                        content_hash=h))
                continue
            agent_text = ""
            if sig.agent is not None and raw.host == self_host:
                agent_text = last_messages(
                    sig.agent.session_id, _events_db_path(),
                    max_chars=self.config.tmux_agent_max_chars)
            jobs[key] = self._llm_job(raw, sig, agent_text)

        if not jobs:
            self._maybe_regenerate_summaries(self._clock())
            return
        results = self._scheduler.run(list(jobs.items()))

        for key, phrase in results.items():
            raw = raws.get(key)
            prev = phrases.get(key)
            saved = phrase
            if phrase.error and not phrase.text:
                self._retry_after[key] = now + RETRY_AFTER
            else:
                self._retry_after.pop(key, None)
            if phrase.error and not phrase.text and prev is not None:
                saved = Phrase(
                    text=prev.text, light=prev.light, reason=prev.reason,
                    detail=prev.detail, generated_at=prev.generated_at,
                    server=prev.server, content_hash=prev.content_hash,
                    error=phrase.error)
            saved.text = redact(saved.text)
            saved.reason = redact(saved.reason)
            saved.detail = redact(saved.detail)
            saved.error = redact(saved.error)
            llm_category, llm_cmd, final_category = self._resolve_category(
                key, raw, phrase)
            saved.llm_category = llm_category
            saved.llm_category_cmd = llm_cmd
            self.store.save_phrase(key, saved, llm_category=llm_category,
                                   llm_category_cmd=llm_cmd)
            with self._lock:
                self._phrases[key] = saved
                current_sig = self._signals.get(key)
                if current_sig is not None and raw is not None:
                    current_sig.category = final_category or _programmatic_category(raw)
            if raw is not None:
                self._record_phrase_event(key, raw, signals.get(key),
                                          saved.text, now)
                win_key = f"{raw.host}/{raw.session}/{raw.window_id}"
                previous_text = prev.text if prev is not None else ""
                previous_detail = prev.detail if prev is not None else ""
                if (saved.text != previous_text
                        or saved.detail != previous_detail):
                    with self._lock:
                        self._mark_summary_dirty_locked(win_key, now)

        self._maybe_regenerate_summaries(self._clock())

    def _resolve_category(self, key: str, raw: PaneRaw | None,
                          phrase: Phrase) -> tuple[str, str, str]:
        programmatic = _programmatic_category(raw) if raw is not None else ""
        signature = _category_signature(raw) if raw is not None else ""
        clear = False
        with self._lock:
            cached = self._llm_categories.get(key)
            if cached is not None and raw is not None and cached[1] != signature:
                self._llm_categories.pop(key, None)
                cached = None
                clear = True
            llm_category = getattr(phrase, "llm_category", "")
            if llm_category not in CATEGORIES:
                llm_category = ""
            if llm_category and raw is not None:
                if llm_category != programmatic:
                    cached = (llm_category, signature)
                    self._llm_categories[key] = cached
                else:
                    self._llm_categories.pop(key, None)
                    cached = None
                    clear = True
        if clear:
            self._clear_stored_category(key)
        if cached is not None:
            return cached[0], cached[1], cached[0]
        return "", "", programmatic

    def _llm_job(self, raw: PaneRaw, sig: Signals, agent_text: str):
        def job() -> Phrase:
            ctx_mod = _context_module()
            llm_mod = _llm_module()
            ctx = ctx_mod.build(
                raw.content or "", agent_text=agent_text,
                max_chars=self.config.tmux_max_chars,
                agent_max_chars=self.config.tmux_agent_max_chars)
            category = sig.category if sig.category in CATEGORIES else CAT_OTHER
            summary = (f"categoría={category} comando={raw.command} "
                       f"estado={sig.state} luz={sig.light} "
                       f"motivos={', '.join(sig.reasons)} "
                       f"ubicación={sig.location}")
            phrase = llm_mod.phrase_for_pane(self.llm_client, ctx, summary,
                                             category=category,
                                             conversation=f"pane:{raw.key}")
            # The hash of the screen the phrase was made from: an unchanged
            # pane is not asked again.
            phrase.content_hash = sig.content_hash
            return phrase
        return job

    def _mark_summary_dirty_locked(self, win_key: str, now: float) -> None:
        """A real change (phrase text/detail or light): the summary is stale.

        Call with ``self._lock`` held. A real change also re-arms the single
        automatic retry after an LLM failure.
        """
        self._summary_dirty.setdefault(win_key, float(now))
        self._summary_retried.discard(win_key)

    def summary_pending_windows(self) -> set[str]:
        """Window keys whose summary does not reflect a real change yet."""
        with self._lock:
            return (set(self._summary_dirty) | set(self._summary_inflight)
                    | set(self._summary_failed))

    def wait_summaries(self, timeout: float | None = None) -> None:
        """Wait for the summary regenerations launched so far."""
        with self._lock:
            threads = list(self._summary_threads)
        deadline = None if timeout is None else time.monotonic() + timeout
        for thread in threads:
            remaining = (None if deadline is None
                         else max(0.0, deadline - time.monotonic()))
            thread.join(remaining)
        with self._lock:
            self._summary_threads = [t for t in self._summary_threads
                                     if t.is_alive()]

    def _maybe_regenerate_summaries(self, now: float) -> None:
        """Launch the regenerations that are due, without waiting for them.

        At most the free concurrency capacity (``summary_max_concurrent``
        minus the ones in flight) and the rest of the per-minute budget are
        launched per pass; the other dirty windows wait for a later pass.
        The window list, the snapshot of its panes and the bookkeeping are
        taken under one lock, so a change that lands while a call runs marks
        the window dirty again for the next pass.
        """
        now = float(now)
        debounce = float(getattr(self.config, "tmux_summary_debounce_s",
                                 15.0) or 0.0)
        max_per_minute = max(1, int(
            getattr(self.config, "tmux_summary_max_per_minute", 12) or 12))
        max_concurrent = max(1, int(
            getattr(self.config, "tmux_summary_max_concurrent", 2) or 2))
        muted = self.muted_keys()
        launched: list[tuple[str, list[PaneRaw]]] = []
        with self._lock:
            self._summary_recent = [t for t in self._summary_recent
                                    if t > now - 60.0]
            if not self._summary_dirty:
                return
            groups: dict[str, list[PaneRaw]] = {}
            for raw in self._raws.values():
                win_key = f"{raw.host}/{raw.session}/{raw.window_id}"
                groups.setdefault(win_key, []).append(raw)
            for win_key in [key for key in self._summary_dirty
                            if key not in groups]:
                self._summary_dirty.pop(win_key, None)
            budget = min(max_per_minute - len(self._summary_recent),
                         max_concurrent - len(self._summary_inflight))
            if budget <= 0:
                return
            for win_key, _since in sorted(self._summary_dirty.items(),
                                          key=lambda item: (item[1], item[0])):
                if win_key in self._summary_inflight:
                    continue
                group = sorted(groups[win_key],
                               key=lambda raw: raw.pane_index)
                if mute_key(group[0]) in muted:
                    continue
                last = self._summary_last.get(win_key)
                if last is not None and (now - last) < debounce:
                    continue
                launched.append((win_key, group))
                if len(launched) >= budget:
                    break
            if not launched:
                return
            keys = {raw.key for _win, group in launched for raw in group}
            raws = {key: raw for key, raw in self._raws.items() if key in keys}
            # Copies: the sweep updates Signals in place.
            signals = {key: copy.copy(sig)
                       for key, sig in self._signals.items() if key in keys}
            phrases = {key: ph for key, ph in self._phrases.items()
                       if key in keys}
            for win_key, _group in launched:
                self._summary_dirty.pop(win_key, None)
                self._summary_inflight.add(win_key)
                self._summary_last[win_key] = now
                self._summary_recent.append(now)

        threads = []
        for win_key, group in launched:
            thread = threading.Thread(
                target=self._regenerate_summary,
                args=(win_key, group, signals, phrases, raws, now),
                name="tmux-summary", daemon=True)
            threads.append(thread)
        with self._lock:
            self._summary_threads = [t for t in self._summary_threads
                                     if t.is_alive()] + threads
        for thread in threads:
            thread.start()
        if not self._summary_background:
            for thread in threads:
                thread.join()

    @staticmethod
    def _summary_is_good(summary: Phrase | None) -> bool:
        """A summary worth keeping when a later LLM call fails."""
        if summary is None or not summary.text:
            return False
        return bool(getattr(summary, "from_llm", False)) or not summary.error

    def _regenerate_summary(self, win_key: str, group: list[PaneRaw],
                            signals: dict[str, Signals],
                            phrases: dict[str, Phrase],
                            raws: dict[str, PaneRaw],
                            snapshot_at: float) -> None:
        try:
            with self._summary_semaphore:
                summary = self._summarize(
                    group[0].window_name, [raw.key for raw in group],
                    signals, phrases, raws, snapshot_at,
                    conversation=f"window:{win_key}")
            failed = bool(getattr(summary, "llm_failed", False))
            with self._lock:
                previous = self._summaries.get(win_key)
                revision = int(getattr(previous, "revision", 0) or 0)
                if failed and self._summary_is_good(previous):
                    # Keep the last good summary (same content, time and
                    # revision); only the error is new.
                    kept = Phrase(
                        text=previous.text, generated_at=previous.generated_at,
                        server=previous.server, error=summary.error,
                        bullets=list(previous.bullets),
                        full_text=previous.full_text,
                        pane_ids=list(previous.pane_ids), revision=revision)
                    kept.from_llm = True
                    summary = kept
                else:
                    summary.revision = revision + 1
                summary.text = redact(summary.text)
                summary.error = redact(summary.error)
                if failed:
                    self._summary_failed.add(win_key)
                    if win_key not in self._summary_retried:
                        # One automatic retry after the debounce interval
                        # (counted from this launch); then wait for a real
                        # change.
                        self._summary_retried.add(win_key)
                        self._summary_dirty.setdefault(win_key, snapshot_at)
                else:
                    self._summary_failed.discard(win_key)
                    self._summary_retried.discard(win_key)
            self.store.save_summary(win_key, summary)
            with self._lock:
                self._summaries[win_key] = summary
        except Exception:
            log.warning("resumen tmux falló para %s", win_key, exc_info=True)
        finally:
            with self._lock:
                self._summary_inflight.discard(win_key)

    @staticmethod
    def _summary_names(window_name: str,
                       raws: dict[str, PaneRaw]) -> list[str]:
        names = [window_name]
        for raw in raws.values():
            names.append(raw.window_name)
            if raw.path:
                names.append(raw.path.rstrip("/").rsplit("/", 1)[-1])
        return names

    @staticmethod
    def _fallback_bullets(items: list[dict], privacy) -> list[str]:
        ordered = sorted(enumerate(items),
                         key=lambda pair: (severity(pair[1]["light"]),
                                           pair[0]))
        bullets: list[str] = []
        for _index, item in ordered:
            if len(bullets) >= SUMMARY_MAX_BULLETS:
                break
            text = item["text"] or state_label(item["light"], item["state"])
            if not text:
                continue
            role = item["role_label"]
            line = f"{role}: {text}" if role else text
            line = cut_words(redact(privacy(line)), SUMMARY_BULLET_LIMIT)
            if line:
                bullets.append(line)
        return bullets

    @staticmethod
    def _fallback_full(items: list[dict], privacy, summary_text: str) -> str:
        pieces = []
        for item in items:
            text = item["text"] or state_label(item["light"], item["state"])
            if not text:
                continue
            role = item["role_label"]
            pieces.append(f"{role}: {text}" if role else text)
        source = "; ".join(pieces) if pieces else summary_text
        full = cut_words(redact(privacy(source)), SUMMARY_FULL_LIMIT)
        if not full:
            full = cut_words(redact(privacy(summary_text)), SUMMARY_FULL_LIMIT)
        return full

    def _summarize(self, window_name: str, pane_keys: list[str],
                   signals: dict[str, Signals], phrases: dict[str, Phrase],
                   raws: dict[str, PaneRaw], now: float, *,
                   conversation: str | None = None) -> Phrase:
        hide = bool(getattr(self.config, "hide_project_names", False))
        names = self._summary_names(window_name, raws) if hide else []

        def privacy(text: object) -> str:
            out = redact(str(text or ""))
            if hide:
                out = mask_visible_names(out, names, True)
            return redact(out)

        items = []
        for key in pane_keys:
            raw = raws.get(key)
            sig = signals.get(key)
            ph = phrases.get(key)
            role = raw.role_label if raw is not None else ""
            if hide and role:
                role = mask_visible_names(role, names, True)
            role = redact(role) if role else ""
            text = ph.text if ph is not None else ""
            if hide and text:
                text = mask_visible_names(text, names, True)
            text = redact(text) if text else ""
            items.append({
                "key": key,
                "text": text,
                "role_label": role,
                "light": sig.light if sig is not None else LIGHT_GREY,
                "state": sig.state if sig is not None else "",
            })
        texts = [item["text"] for item in items]
        covered = [item["key"] for item in items if item["text"]]
        window_for_llm = (mask_visible_names(window_name, [window_name], True)
                          if hide else window_name)
        result: Phrase | None = None
        error = ""
        llm_mod = None
        if self.llm_client is not None and any(texts):
            llm_mod = _llm_module()
            try:
                result = llm_mod.summary_for_window(
                    self.llm_client, window_for_llm, texts,
                    conversation=conversation)
                if result is None:
                    error = "respuesta inválida del LLM"
                elif not result.text:
                    error = result.error or "respuesta inválida del LLM"
                    result = None
                elif result.error:
                    error = result.error
                    result = None
            except getattr(llm_mod, "LLMUnavailable", Exception) as exc:
                log.warning("resumen LLM falló para %s: %s", window_name, exc)
                error = str(exc) or "LLM no disponible"
                result = None
        elif self.llm_client is not None and not any(texts):
            error = "sin frases de pane"

        if result is None:
            states = [(signals[k].state, signals[k].light)
                      for k in pane_keys if k in signals]
            fallback_fn = (getattr(llm_mod, "fallback_summary", None)
                           if llm_mod is not None else None)
            fallback = (fallback_fn(states) if fallback_fn is not None
                        else _fallback_summary(states))
            summary = Phrase(
                text=cut_words(redact(privacy(fallback)), SUMMARY_LIMIT),
                generated_at=now,
                error=redact(privacy(error)) if error else "")
            # The LLM was asked and failed (not "no client" / "no phrases").
            summary.llm_failed = bool(llm_mod is not None and error)
            summary.bullets = self._fallback_bullets(items, privacy)
            summary.full_text = self._fallback_full(items, privacy,
                                                    summary.text)
            summary.pane_ids = list(pane_keys)
            return summary

        summary = result
        raw_bullets = list(getattr(summary, "bullets", []) or [])
        bullet_panes = list(getattr(summary, "bullet_panes", []) or [])
        bullets: list[str] = []
        for index, bullet in enumerate(raw_bullets[:SUMMARY_MAX_BULLETS]):
            pane_index = (bullet_panes[index]
                          if index < len(bullet_panes) else None)
            role = ""
            if pane_index is not None and 0 <= pane_index < len(items):
                role = items[pane_index]["role_label"]
            line = f"{role}: {bullet}" if role else str(bullet)
            line = cut_words(redact(privacy(line)), SUMMARY_BULLET_LIMIT)
            if line:
                bullets.append(line)
        if not bullets:
            bullets = self._fallback_bullets(items, privacy)
        summary.bullets = bullets[:SUMMARY_MAX_BULLETS]
        full = getattr(summary, "full_text", "") or ""
        summary.full_text = cut_words(
            redact(privacy(full)), SUMMARY_FULL_LIMIT)
        if not summary.full_text:
            summary.full_text = self._fallback_full(
                items, privacy, summary.text)
        summary.pane_ids = covered or list(pane_keys)
        # The snapshot time (the phrases and lights the prompt was built
        # from), not the end of the call.
        summary.generated_at = now
        summary.from_llm = True
        summary.text = cut_words(redact(privacy(summary.text)),
                                 SUMMARY_LIMIT)
        summary.error = redact(privacy(error)) if error else ""
        return summary

    def live_attention(self) -> dict:
        """The current attention of every pane (key -> PaneAttention)."""
        with self._lock:
            return dict(self._attention)

    def document(self) -> dict:
        now = self._clock()
        with self._lock:
            hosts = list(self._hosts.values())
            raws = dict(self._raws)
            signals = dict(self._signals)
            attention = dict(self._attention)
            phrases = dict(self._phrases)
            summaries = dict(self._summaries)
            queue = self._queue
            pending_windows = self.summary_pending_windows()
        views = [
            PaneView(raw=raw, signals=signals[raw.key],
                     phrase=phrases.get(raw.key),
                     attention=attention.get(raw.key))
            for raw in raws.values() if raw.key in signals
        ]
        if self.llm_client is not None:
            try:
                llm_status = dict(self.llm_client.status())
            except Exception as exc:
                log.warning("status del cliente LLM falló: %s", exc)
                llm_status = {"servers": [], "requests_per_min": 0}
            llm_status["queue"] = queue
        else:
            llm_status = {"servers": [], "queue": 0, "requests_per_min": 0}
        return api_document(
            hosts, views, summaries, llm_status, now,
            agent_url=getattr(self.config, "tmux_dashboard_url", ""),
            hide_project_names=getattr(self.config, "hide_project_names", False),
            muted=self.muted_keys(), orders=self.orders(),
            pending_windows=pending_windows)

    def pane_tail(self, key: str) -> dict:
        with self._lock:
            raw = self._raws.get(key)
            sig = self._signals.get(key)
        if raw is None:
            return {"key": key, "error": "pane desconocido"}
        if sig is not None and sig.private:
            return {"key": key, "private": True}
        lines = _context_module().tail_lines(raw.content or "", 40)
        return {"key": key, "lines": lines}

    def _warn_cloud_servers(self) -> None:
        servers = getattr(self.llm_client, "servers", None)
        if not servers:
            return
        try:
            llm_mod = _llm_module()
            is_local = llm_mod.server_is_local
        except Exception:
            return
        for server in servers:
            try:
                if is_local(server):
                    continue
            except Exception:
                continue
            log.warning(
                "[tmux] el servidor LLM %s no es local: se le manda "
                "contenido redactado de los panes fuera de esta máquina "
                "(opt-in)", getattr(server, "name", "?"))
            mode = str(getattr(self.config, "tmux_privacy", "shared")
                       or "shared").lower()
            if mode != "shared":
                log.warning(
                    "[tmux] privacy = %s: la pantalla y los mensajes de sesión "
                    "de los proyectos de la denylist compartida también van "
                    "a %s", mode, getattr(server, "name", "?"))

    def start(self) -> None:
        self._warn_cloud_servers()
        self._stop.clear()
        self._summary_background = True
        self._threads = []
        self._start_thread("tmux-local",
                           lambda: self._loop(self.sweep_local,
                                              self.config.tmux_local_interval))
        for host in self.config.tmux_hosts:
            self._start_thread(
                f"tmux-remote-{host}",
                lambda h=host: self._loop(
                    lambda: self.sweep_remote(h),
                    self.config.tmux_remote_interval))
        self._start_thread("tmux-phrases", self._phrases_loop)

    def _start_thread(self, name: str, target) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        self._threads.append(thread)

    def _loop(self, fn, interval: float) -> None:
        while not self._stop.is_set():
            try:
                fn()
            except Exception:
                log.warning("barrido tmux falló", exc_info=True)
            self._stop.wait(interval)

    def _phrases_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh_phrases()
            except Exception:
                log.warning("refresco de frases tmux falló", exc_info=True)
            try:
                now = self._clock()
                if now - self._last_prune >= 3600:
                    self.store.prune(self.config.tmux_history_days, now)
                    self._last_prune = now
            except Exception:
                log.warning("poda de historial tmux falló", exc_info=True)
            self._stop.wait(5.0)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        self._threads = []
        self.wait_summaries(timeout=5)
