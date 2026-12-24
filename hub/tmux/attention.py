"""Two-axis pane state: activity and what needs the user's attention.

Pure module (no I/O, injectable clock via the caller's ``now``).  Colours are
derived from both axes, with a short debounce for amber/grey so one noisy
sweep does not flicker the light.
"""
from __future__ import annotations

from dataclasses import dataclass

from hub.tmux.category import categorize
from hub.tmux.model import (CAT_AGENT, CAT_OTHER, CAT_SHELL_RUNNING,
                            LIGHT_AMBER, LIGHT_GREEN,
                            LIGHT_GREY, LIGHT_RED, STATE_ACTIVE, STATE_ERROR,
                            STATE_STUCK, STATE_WAITING, PaneRaw, Signals)
from hub.tmux.signals import fingerprint

ACT_WORKING, ACT_IDLE, ACT_DEAD = "trabajando", "quieto", "muerto"
# Optional per-pane role, only from a tmux user option the user sets
# (``@mool-role``); nothing is inferred from names or folders.
ROLE_AUTO, ROLE_SUPERVISED, ROLE_SILENT = "auto", "supervisado", "silencioso"
ORIGIN_YOURS, ORIGIN_AUTOMATIC = "tuya", "automática"
ATT_NEEDS, ATT_REVIEW, ATT_NONE = "te_necesita", "para_revisar", "nada"


@dataclass
class Params:
    sweep_s: float
    green_exit: float
    color_entry: float
    stuck: float
    error_red: float
    review_expires: float
    typing_idle: float = 15.0

    @classmethod
    def for_sweep(cls, s: float, review_expires: float = 3600.0) -> "Params":
        s = float(s)
        return cls(
            sweep_s=s,
            green_exit=max(24.0 * s, 120.0),
            color_entry=max(2.0 * s, 10.0),
            stuck=max(120.0 * s, 600.0),
            error_red=max(120.0 * s, 600.0),
            review_expires=float(review_expires),
            typing_idle=max(3.0 * s, 15.0),
        )


@dataclass
class PaneAttention:
    activity: str
    attention: str
    light: str
    reason: str
    finished_at: float | None
    last_activity_at: float | None
    seen: bool
    typing: bool = False
    last_typing_at: float | None = None
    input_sent_at: float | None = None
    light_changed_at: float | None = None


@dataclass
class _PaneState:
    last_hash: str | None = None
    last_event_at: float | None = None
    last_activity_at: float | None = None
    last_progress_at: float | None = None
    working: bool = False
    finished_at: float | None = None
    error_since: float | None = None
    auto_seen_at: float | None = None
    shown_light: str | None = None
    light_changed_at: float | None = None
    pending_light: str | None = None
    pending_since: float | None = None
    prev_input_hash: str | None = None
    typing: bool = False
    typing_changed_at: float | None = None
    review_wanted: bool = True    # whether the current finish asks for a review (rule A / role)
    last_typing_at: float | None = None
    input_sent_at: float | None = None


def _max_ts(current: float | None, candidate: float | None) -> float | None:
    if candidate is None:
        return current
    if current is None:
        return candidate
    return max(current, candidate)


def _category(raw: PaneRaw, sig: Signals) -> str:
    category = str(getattr(sig, "category", "") or "")
    if category and category != CAT_OTHER:
        return category
    procs = getattr(raw, "procs", None) or []
    if isinstance(procs, str):
        procs = [procs]
    return categorize(raw.command, procs, raw.title)


def _finished_matches(seen_at, finished_at: float | None) -> bool:
    if finished_at is None or seen_at is None:
        return False
    try:
        return abs(float(seen_at) - float(finished_at)) < 1e-6
    except (TypeError, ValueError):
        return False


def _wants_review(role: str, origin: str | None) -> bool:
    """Rule A: a finished turn asks for review unless its instruction was
    automatic. A ``@mool-role`` set by the user overrides it."""
    role = (role or "").strip().lower()
    if role == ROLE_SILENT:
        return False
    if role == ROLE_SUPERVISED:
        return True
    return origin != ORIGIN_AUTOMATIC   # yours or unknown: review


def _minutes(now: float, then: float) -> int:
    return max(0, int(max(0.0, now - then) // 60))


class AttentionTracker:
    """Tracks activity and attention per pane across sweeps."""

    def __init__(self, params: Params):
        self.params = params
        self._state: dict[str, _PaneState] = {}
        self._auto_pending: dict[str, float] = {}
        self._restored: dict[str, float] = {}
        self._pending_reviews: dict[str, float] = {}

    def restore_reviews(self, pending: dict[str, float]) -> None:
        """Pending reviews saved before a restart (key -> finished_at)."""
        self._restored = {str(k): float(v) for k, v in (pending or {}).items()}

    def pending_reviews(self) -> dict[str, float]:
        """Turn-finished reviews pending now (key -> finished_at), to persist."""
        return dict(self._pending_reviews)

    def drain_auto_seen(self) -> dict[str, float]:
        """Seen marks detected automatically since the last drain."""
        out = dict(self._auto_pending)
        self._auto_pending.clear()
        return out

    def update(self, items: list[tuple[PaneRaw, Signals]], now: float,
               seen: dict[str, float] | None = None,
               origins: dict[str, str] | None = None,
               questions: dict[str, float] | None = None
               ) -> dict[str, PaneAttention]:
        """``origins``: pane key -> origin of its last instruction
        (``"tuya"`` / ``"automática"``); a pane without one is unknown.
        ``questions``: pane key -> moment of the agent's last message when it
        ends with a question for the user (see ``hub.tmux.question``)."""
        now = float(now)
        seen = seen or {}
        origins = origins or {}
        questions = questions or {}
        pending: dict[str, float] = {}
        out: dict[str, PaneAttention] = {}
        new_states: dict[str, _PaneState] = {}
        for raw, sig in items:
            key = raw.key
            st = self._state.get(key)
            first = st is None
            if st is None:
                st = _PaneState()
                restored = self._restored.pop(key, None)
                if restored is not None and now - restored < self.params.review_expires:
                    st.finished_at = restored
            prev_hash = st.last_hash
            prev_event = st.last_event_at
            was_working = st.working

            cur_hash = sig.content_hash or fingerprint(raw.content or "")
            hash_changed = (not first and prev_hash is not None
                            and cur_hash != prev_hash)
            agent = sig.agent
            cur_event = agent.last_event_at if agent is not None else None
            new_event = (cur_event is not None
                         and (prev_event is None or cur_event > prev_event))
            st.last_hash = cur_hash
            st.last_event_at = cur_event

            cur_input = raw.input_hash or ""
            input_changed = cur_input != (st.prev_input_hash or "")
            if (st.prev_input_hash or "") and not cur_input:
                st.input_sent_at = now
            if cur_input:
                # Only a change between two sweeps is typing: text left in the
                # box when the pane is first seen is not.
                if st.prev_input_hash is not None and cur_input != st.prev_input_hash:
                    st.typing = True
                    st.typing_changed_at = now
                elif (st.typing and st.typing_changed_at is not None
                      and now - st.typing_changed_at >= self.params.typing_idle):
                    st.typing = False
            else:
                st.typing = False
                st.typing_changed_at = None
            st.prev_input_hash = cur_input
            typing = st.typing
            if typing:
                st.last_typing_at = now
            screen_changed = hash_changed and not input_changed

            claude_exact = bool(
                agent is not None and agent.provider == "claude"
                and getattr(agent, "confidence", "exacto") == "exacto")
            claude_status = ((agent.status or "").strip().lower()
                             if claude_exact and agent is not None else "")
            claude_busy = claude_status in ("busy", "shell")
            claude_idle = claude_status == "idle"

            sig_state = (sig.state or "").strip()
            error_now = sig_state == STATE_ERROR
            marker_present = (not claude_idle and not raw.dead
                              and sig_state in (STATE_ACTIVE, STATE_STUCK))

            if first:
                st.last_progress_at = now
            act_ts = st.last_activity_at
            if not claude_idle and not raw.dead:
                if screen_changed:
                    act_ts = _max_ts(act_ts, now)
                    st.last_progress_at = now
                if new_event:
                    event_ts = float(cur_event)
                    event_ts = min(event_ts, now)
                    act_ts = _max_ts(act_ts, event_ts)
                    st.last_progress_at = _max_ts(st.last_progress_at,
                                                  event_ts)
                if claude_busy:
                    act_ts = _max_ts(act_ts, now)
                    st.last_progress_at = now
                if marker_present:
                    act_ts = _max_ts(act_ts, now)
            st.last_activity_at = act_ts

            if raw.dead:
                working = False
            elif claude_idle:
                working = False
            elif claude_busy:
                working = True
            else:
                working = (act_ts is not None
                           and (now - act_ts) < self.params.green_exit)

            if working:
                if st.error_since is None:
                    st.finished_at = None
            elif was_working and st.error_since is None:
                st.finished_at = now
                st.review_wanted = _wants_review(
                    getattr(raw, "role", ""), origins.get(key))

            if error_now:
                if st.error_since is None:
                    st.error_since = now
                st.finished_at = st.error_since
            elif st.error_since is not None:
                if working or screen_changed:
                    st.error_since = None
                    if working:
                        st.finished_at = None
            st.working = working

            if raw.dead:
                activity = ACT_DEAD
            elif working:
                activity = ACT_WORKING
            else:
                activity = ACT_IDLE

            stuck_now = (
                not raw.dead and not claude_idle and not claude_busy
                and marker_present and st.last_progress_at is not None
                and now - st.last_progress_at >= self.params.stuck)
            error_needed = (
                st.error_since is not None
                and now - st.error_since < self.params.error_red)

            # A quiet agent whose last message asks the user something: the
            # question's moment is the "finish" a seen mark has to match.
            asked_at = questions.get(key)
            asking = (asked_at is not None and not working and not raw.dead
                      and _category(raw, sig) == CAT_AGENT)
            if asking and (st.finished_at is None
                           or abs(st.finished_at - float(asked_at)) > 1e-6):
                st.finished_at = float(asked_at)
                st.review_wanted = True
            seen_at = seen.get(key)
            seen_current = _finished_matches(seen_at, st.finished_at)
            if (not seen_current and st.finished_at is not None
                    and st.auto_seen_at == st.finished_at):
                seen_current = True
            if not seen_current and st.finished_at is not None:
                if typing:
                    seen_current = True
                    if st.auto_seen_at != st.finished_at:
                        st.auto_seen_at = st.finished_at
                        self._auto_pending[key] = st.finished_at
                elif (raw.active and raw.window_active
                        and raw.session_attached > 0
                        and raw.client_activity > st.finished_at):
                    seen_current = True
                    if st.auto_seen_at != st.finished_at:
                        st.auto_seen_at = st.finished_at
                        self._auto_pending[key] = st.finished_at

            attention = ATT_NONE
            reason = ""
            if raw.dead:
                attention = ATT_NEEDS
                reason = "te necesita: proceso terminado"
            elif sig_state == STATE_WAITING:
                attention = ATT_NEEDS
                reason = "te necesita: pide permiso"
            elif stuck_now:
                attention = ATT_NEEDS
                reason = "te necesita: trabado"
            elif error_needed:
                attention = ATT_NEEDS
                reason = "te necesita: error al final"
            elif asking and not seen_current:
                attention = ATT_NEEDS
                reason = "te necesita: te hizo una pregunta"
            elif st.finished_at is not None and not seen_current:
                error_origin = (
                    st.error_since is not None
                    and abs(st.error_since - st.finished_at) < 1e-6)
                cat = _category(raw, sig)
                supervised = ((getattr(raw, "role", "") or "").strip().lower()
                              == ROLE_SUPERVISED)
                # An explicit "supervisado" role makes any pane reviewable.
                eligible = error_origin or supervised or (
                    cat in (CAT_AGENT, CAT_SHELL_RUNNING) and st.review_wanted)
                fresh = (now - st.finished_at) < self.params.review_expires
                if eligible and fresh:
                    attention = ATT_REVIEW
                    if not error_origin:
                        pending[key] = st.finished_at
                    reason = (f"para revisar: terminó hace "
                              f"{_minutes(now, st.finished_at)} min")
            if not reason:
                if activity == ACT_WORKING:
                    reason = "trabajando"
                else:
                    reason = "quieto"
            if typing:
                reason = "tú escribiendo"

            if attention == ATT_NEEDS:
                desired = LIGHT_RED
            elif activity == ACT_WORKING:
                desired = LIGHT_GREEN
            elif attention == ATT_REVIEW:
                desired = LIGHT_AMBER
            else:
                desired = LIGHT_GREY

            # A seen mark is the user's own action: it clears amber at once.
            light = self._shown_light(st, desired, now,
                                      immediate=seen_current and desired == LIGHT_GREY)
            out[key] = PaneAttention(
                activity=activity,
                attention=attention,
                light=light,
                reason=reason,
                finished_at=st.finished_at,
                last_activity_at=st.last_activity_at,
                seen=seen_current,
                typing=typing,
                last_typing_at=st.last_typing_at,
                input_sent_at=st.input_sent_at,
                light_changed_at=st.light_changed_at,
            )
            new_states[key] = st
        self._state = new_states
        self._pending_reviews = pending
        return out

    def _shown_light(self, st: _PaneState, desired: str, now: float,
                     immediate: bool = False) -> str:
        if st.shown_light is None:
            st.shown_light = desired
            st.light_changed_at = now
            st.pending_light = None
            st.pending_since = None
            return desired
        if desired == st.shown_light:
            st.pending_light = None
            st.pending_since = None
            return st.shown_light
        if immediate or desired in (LIGHT_RED, LIGHT_GREEN):
            st.shown_light = desired
            st.light_changed_at = now
            st.pending_light = None
            st.pending_since = None
            return desired
        if desired != st.pending_light:
            st.pending_light = desired
            st.pending_since = now
        if (st.pending_since is not None
                and now - st.pending_since >= self.params.color_entry):
            st.shown_light = desired
            st.light_changed_at = now
            st.pending_light = None
            st.pending_since = None
        return st.shown_light
