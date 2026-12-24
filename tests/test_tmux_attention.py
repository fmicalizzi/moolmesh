"""hub.tmux.attention: activity/attention axes, debounce and seen marks."""
from hub.tmux.attention import (ACT_DEAD, ACT_IDLE, ACT_WORKING, ATT_NEEDS,
                                ATT_NONE, ATT_REVIEW, AttentionTracker, Params)
from hub.tmux.model import (CAT_AGENT, CAT_FLOW_MONITOR, CAT_SHELL_IDLE,
                            LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_ERROR, STATE_IDLE,
                            STATE_WAITING, AgentLink, PaneRaw, Signals)


def _raw(pid="%1", command="opencode", content="", dead=False, active=True,
         window_active=True, attached=0, client_activity=0, procs=None,
         input_hash=""):
    raw = PaneRaw(host="devbox", session="lab", window_index=0,
                  window_name="w", window_id="@1", pane_id=pid,
                  pane_index=0, pid=100, command=command, path="/tmp/acme",
                  title="", active=active, dead=dead, window_activity=0,
                  width=80, height=24, content=content,
                  window_active=window_active, session_attached=attached,
                  client_activity=client_activity, input_hash=input_hash)
    raw.procs = list(procs or [])
    return raw


def _sig(raw, *, state=STATE_IDLE, content_hash="h", agent=None,
         category="otro"):
    sig = Signals(state=state, light=LIGHT_GREY, reasons=[],
                  content_hash=content_hash, changed_at=0.0,
                  category=category, agent=agent)
    return sig


def _event(ts, provider="opencode", status="", confidence="probable",
           session_id="s1"):
    return AgentLink(provider=provider, session_id=session_id, status=status,
                     confidence=confidence, last_event_at=ts)


def _sweep(tracker, raw, sig, now, seen=None):
    return tracker.update([(raw, sig)], now, seen)["devbox/%1"]


def test_params_for_sweep_floors_and_multiples():
    p5 = Params.for_sweep(5)
    assert (p5.sweep_s, p5.green_exit, p5.color_entry, p5.stuck,
            p5.error_red, p5.review_expires, p5.typing_idle) == (
        5, 120, 10, 600, 600, 3600, 15)
    p30 = Params.for_sweep(30)
    assert (p30.sweep_s, p30.green_exit, p30.color_entry, p30.stuck,
            p30.error_red, p30.review_expires, p30.typing_idle) == (
        30, 720, 60, 3600, 3600, 3600, 90)
    p1 = Params.for_sweep(1)
    assert (p1.green_exit, p1.color_entry, p1.stuck, p1.error_red,
            p1.typing_idle) == (120, 10, 600, 600, 15)


def test_light_changed_at_tracks_the_shown_light():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    red = Signals(state=STATE_WAITING, light=LIGHT_RED, reasons=[],
                  content_hash="a", changed_at=0.0, category="otro")
    pa = tracker.update([(raw, red)], 50.0)["devbox/%1"]
    assert pa.light == LIGHT_RED and pa.light_changed_at == 50.0
    pa = tracker.update([(raw, red)], 80.0)["devbox/%1"]
    assert pa.light_changed_at == 50.0
    grey = Signals(state=STATE_IDLE, light=LIGHT_GREY, reasons=[],
                   content_hash="a", changed_at=0.0, category="otro")
    pa = tracker.update([(raw, grey)], 90.0)["devbox/%1"]
    assert pa.light == LIGHT_RED and pa.light_changed_at == 50.0
    pa = tracker.update([(raw, grey)], 100.0)["devbox/%1"]
    assert pa.light == LIGHT_GREY and pa.light_changed_at == 100.0


def test_claude_busy_and_shell_stay_working_green_without_screen_changes():
    for status in ("busy", "shell"):
        tracker = AttentionTracker(Params.for_sweep(5))
        raw = _raw(command="claude")
        sig = _sig(raw, agent=_event(0, provider="claude", status=status,
                                     confidence="exacto"))
        for t in (0.0, 100.0, 300.0, 700.0):
            pa = _sweep(tracker, raw, sig, t)
            assert pa.activity == ACT_WORKING
            assert pa.light == LIGHT_GREEN
            assert pa.attention == ATT_NONE
            assert pa.reason == "trabajando"


def test_claude_idle_exits_working_immediately_and_ignores_screen():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="claude")
    busy = _sig(raw, agent=_event(0, provider="claude", status="busy",
                                  confidence="exacto"))
    pa = _sweep(tracker, raw, busy, 0.0)
    assert pa.activity == ACT_WORKING and pa.light == LIGHT_GREEN

    idle = _sig(raw, state=STATE_ACTIVE, content_hash="changed",
                agent=_event(0, provider="claude", status="idle",
                             confidence="exacto"))
    pa = _sweep(tracker, raw, idle, 5.0)
    assert pa.activity == ACT_IDLE
    assert pa.finished_at == 5.0
    assert pa.attention == ATT_REVIEW
    assert pa.light == LIGHT_GREEN  # amber has to hold color_entry
    assert _sweep(tracker, raw, idle, 15.0).light == LIGHT_AMBER


def test_opencode_sixty_second_gaps_stay_green_and_130s_becomes_amber():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    last = 0.0
    for t in range(0, 61, 5):
        if t in (0, 60):
            last = float(t)
        sig = _sig(raw, content_hash="same",
                   agent=_event(last, session_id="s"))
        pa = _sweep(tracker, raw, sig, float(t))
        assert pa.activity == ACT_WORKING
        assert pa.light == LIGHT_GREEN

    tracker = AttentionTracker(Params.for_sweep(5))
    for t in range(0, 131, 5):
        sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
        pa = _sweep(tracker, raw, sig, float(t))
        if t < 120:
            assert pa.activity == ACT_WORKING and pa.light == LIGHT_GREEN
        elif t == 120:
            assert pa.activity == ACT_IDLE
            assert pa.attention == ATT_REVIEW
            assert pa.light == LIGHT_GREEN
        elif t == 125:
            assert pa.light == LIGHT_GREEN
        elif t == 130:
            assert pa.attention == ATT_REVIEW
            assert pa.light == LIGHT_AMBER
            assert "para revisar" in pa.reason
            assert pa.finished_at == 120.0
            assert pa.last_activity_at == 0.0
            assert pa.seen is False


def test_startup_with_quiet_agent_is_grey_nothing_to_do():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    sig = _sig(raw, content_hash="same",
               agent=_event(0, session_id="s"))
    pa = _sweep(tracker, raw, sig, 3 * 3600.0)
    assert pa.activity == ACT_IDLE
    assert pa.attention == ATT_NONE
    assert pa.light == LIGHT_GREY
    assert pa.finished_at is None
    assert pa.seen is False


def _finished_review(tracker):
    raw = _raw(command="opencode")
    pa = None
    for t in range(0, 131, 5):
        sig = _sig(raw, content_hash="same",
                   agent=_event(0, session_id="s"))
        pa = _sweep(tracker, raw, sig, float(t))
    assert pa.attention == ATT_REVIEW and pa.light == LIGHT_AMBER
    return raw, pa


def test_manual_seen_clears_the_review_at_once():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw, pa = _finished_review(tracker)
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    seen = {"devbox/%1": pa.finished_at}
    got = _sweep(tracker, raw, sig, 130.0, seen)
    assert got.attention == ATT_NONE and got.seen is True
    # A seen mark is the user's own action: no color_entry wait.
    assert got.light == LIGHT_GREY and got.reason == "quieto"


def test_auto_seen_when_client_was_active_after_finished():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw, pa = _finished_review(tracker)
    finished = pa.finished_at
    raw.session_attached = 1
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    raw.client_activity = finished - 1
    assert _sweep(tracker, raw, sig, 130.0).seen is False
    raw.client_activity = finished + 1
    got = _sweep(tracker, raw, sig, 130.0)
    assert got.seen is True and got.attention == ATT_NONE
    assert tracker.drain_auto_seen() == {"devbox/%1": finished}
    assert tracker.drain_auto_seen() == {}
    _sweep(tracker, raw, sig, 135.0)
    assert tracker.drain_auto_seen() == {}


def test_finishing_twice_creates_a_new_unseen_finished_at():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    # first finish at t=120
    for t in range(0, 121, 5):
        sig = _sig(raw, content_hash="same",
                   agent=_event(0, session_id="s"))
        pa = _sweep(tracker, raw, sig, float(t))
    first = pa.finished_at
    seen = {"devbox/%1": first}
    pa = _sweep(tracker, raw, sig, 130.0, seen)
    assert pa.attention == ATT_NONE

    # works again at t=300 with a new fingerprint, then finishes
    pa = _sweep(tracker, raw, _sig(raw, content_hash="work2",
                                   agent=_event(300, session_id="s")),
                300.0, seen)
    assert pa.activity == ACT_WORKING and pa.light == LIGHT_GREEN
    pa = None
    for t in range(305, 431, 5):
        sig = _sig(raw, content_hash="work2",
                   agent=_event(300, session_id="s"))
        pa = _sweep(tracker, raw, sig, float(t), seen)
    assert pa.finished_at != first
    assert pa.seen is False
    assert pa.attention == ATT_REVIEW
    assert pa.light == LIGHT_AMBER


def test_shell_error_is_red_for_ten_minutes_then_review_amber():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="bash")
    sig = _sig(raw, state=STATE_ERROR, content_hash="err")
    for t in range(0, 600, 5):
        pa = _sweep(tracker, raw, sig, float(t))
        assert pa.activity == ACT_IDLE
        assert pa.attention == ATT_NEEDS
        assert pa.light == LIGHT_RED
        assert pa.reason == "te necesita: error al final"
    pa = _sweep(tracker, raw, sig, 600.0)
    assert pa.attention == ATT_REVIEW
    assert pa.finished_at == 0.0
    assert pa.light == LIGHT_RED  # amber still holds color_entry
    pa = _sweep(tracker, raw, sig, 610.0)
    assert pa.attention == ATT_REVIEW and pa.light == LIGHT_AMBER


def test_stuck_work_marker_becomes_te_needs_after_stuck():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    sig = _sig(raw, state=STATE_ACTIVE, content_hash="marker")
    for t in range(0, 600, 5):
        pa = _sweep(tracker, raw, sig, float(t))
        assert pa.attention == ATT_NONE
        assert pa.activity == ACT_WORKING and pa.light == LIGHT_GREEN
    pa = _sweep(tracker, raw, sig, 600.0)
    assert pa.attention == ATT_NEEDS
    assert pa.light == LIGHT_RED
    assert pa.reason == "te necesita: trabado"
    assert pa.activity == ACT_WORKING

    # a real screen change resets the stuck timer
    changed = _sig(raw, state=STATE_ACTIVE, content_hash="marker-2")
    pa = _sweep(tracker, raw, changed, 605.0)
    assert pa.attention == ATT_NONE and pa.light == LIGHT_GREEN


def test_flow_monitor_never_becomes_review_amber():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="python3", procs=["monitor.sh"])
    for t in range(0, 131, 5):
        sig = _sig(raw, content_hash="same",
                   agent=_event(0, session_id="mon"))
        pa = _sweep(tracker, raw, sig, float(t))
        assert pa.attention != ATT_REVIEW
        assert pa.light != LIGHT_AMBER
    pa = _sweep(tracker, raw, _sig(raw, content_hash="same",
                                   agent=_event(0, session_id="mon")), 140.0)
    assert pa.attention == ATT_NONE
    assert pa.activity == ACT_IDLE
    assert pa.light == LIGHT_GREY


def test_one_sweep_glitch_does_not_flicker_the_light():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    for t in range(0, 121, 5):
        pa = _sweep(tracker, raw, sig, float(t))
        assert pa.light == LIGHT_GREEN
    # at 120 target is amber; at 125 a new event returns to green
    raw_glitch = _sig(raw, content_hash="same",
                      agent=_event(125, session_id="s"))
    pa = _sweep(tracker, raw, raw_glitch, 125.0)
    assert pa.activity == ACT_WORKING
    assert pa.light == LIGHT_GREEN
    assert pa.attention == ATT_NONE


def test_panes_that_disappear_are_forgotten():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode")
    sig = _sig(raw, state=STATE_ACTIVE, content_hash="marker")
    _sweep(tracker, raw, sig, 0.0)
    _sweep(tracker, raw, sig, 590.0)
    assert tracker.update([], 595.0) == {}
    pa = _sweep(tracker, raw, _sig(raw, state=STATE_IDLE,
                                   content_hash="other"), 600.0)
    assert pa.activity == ACT_IDLE
    assert pa.attention == ATT_NONE


def test_typing_detected_while_input_changes_and_stops_after_typing_idle():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="fixed marker", input_hash="")
    sig = _sig(raw, content_hash="same")
    _sweep(tracker, raw, sig, -5.0)

    raw.input_hash = "draft-1"
    pa = _sweep(tracker, raw, sig, 0.0)
    assert pa.typing is True
    assert pa.activity == ACT_IDLE
    assert pa.reason == "tú escribiendo"
    assert pa.light == LIGHT_GREY
    assert pa.attention == ATT_NONE

    raw.input_hash = "draft-12"
    pa = _sweep(tracker, raw, sig, 5.0)
    assert pa.typing is True and pa.light == LIGHT_GREY

    raw.input_hash = "draft-123"
    pa = _sweep(tracker, raw, sig, 10.0)
    assert pa.typing is True
    assert pa.activity == ACT_IDLE and pa.light == LIGHT_GREY

    # unchanged: still typing before typing_idle (15 s), stopped at it
    pa = _sweep(tracker, raw, sig, 20.0)
    assert pa.typing is True
    pa = _sweep(tracker, raw, sig, 25.0)
    assert pa.typing is False
    assert pa.reason == "quieto"
    assert pa.light == LIGHT_GREY


def test_typing_never_turns_green_and_empty_hash_stops_at_once():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="")
    sig = _sig(raw, content_hash="same")
    _sweep(tracker, raw, sig, -5.0)
    for t, value in ((0.0, "a"), (5.0, "ab"), (10.0, "abc")):
        raw.input_hash = value
        pa = _sweep(tracker, raw, sig, t)
        assert pa.typing is True and pa.activity == ACT_IDLE
        assert pa.light == LIGHT_GREY
    raw.input_hash = ""
    pa = _sweep(tracker, raw, sig, 15.0)
    assert pa.typing is False and pa.activity == ACT_IDLE
    assert pa.light == LIGHT_GREY


def test_typing_marks_finished_as_seen_clears_amber_and_persists_auto_seen():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw, pa = _finished_review(tracker)
    finished = pa.finished_at
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    raw.input_hash = "draft"
    pa = _sweep(tracker, raw, sig, 130.0)
    assert pa.typing is True and pa.seen is True
    assert pa.attention == ATT_NONE
    assert pa.light == LIGHT_GREY
    assert pa.reason == "tú escribiendo"
    assert tracker.drain_auto_seen() == {"devbox/%1": finished}
    assert tracker.drain_auto_seen() == {}

    seen = {"devbox/%1": finished}
    raw.input_hash = "draft more"
    pa = _sweep(tracker, raw, sig, 135.0, seen)
    assert pa.typing is True and pa.seen is True
    assert pa.light == LIGHT_GREY

    # stops typing after typing_idle; the seen finish does not come back
    pa = _sweep(tracker, raw, sig, 150.0, seen)
    assert pa.typing is False
    assert pa.attention == ATT_NONE and pa.seen is True
    assert pa.light == LIGHT_GREY


def test_typing_without_finished_does_not_emit_auto_seen():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="")
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    _sweep(tracker, raw, sig, -5.0)
    raw.input_hash = "draft"
    pa = _sweep(tracker, raw, sig, 0.0)
    assert pa.typing is True and pa.seen is False
    assert tracker.drain_auto_seen() == {}


def test_typing_suppresses_activity_from_marker_hash_change():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="marker")
    sig0 = _sig(raw, content_hash="placeholder")
    pa = _sweep(tracker, raw, sig0, 0.0)
    assert pa.activity == ACT_IDLE and pa.typing is False
    raw.input_hash = "draft"
    sig1 = _sig(raw, content_hash="typed-marker")
    pa = _sweep(tracker, raw, sig1, 5.0)
    assert pa.typing is True
    assert pa.activity == ACT_IDLE and pa.light == LIGHT_GREY
    assert pa.reason == "tú escribiendo"


def test_text_left_in_the_box_on_first_sight_is_not_typing():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="old draft")
    sig = _sig(raw, content_hash="same")
    assert _sweep(tracker, raw, sig, 0.0).typing is False
    assert _sweep(tracker, raw, sig, 5.0).typing is False
    raw.input_hash = "old draft edited"
    assert _sweep(tracker, raw, sig, 10.0).typing is True


def test_last_typing_at_tracks_typing_and_is_kept_after_it_stops():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="")
    sig = _sig(raw, content_hash="same")
    assert _sweep(tracker, raw, sig, 0.0).last_typing_at is None

    raw.input_hash = "draft"
    pa = _sweep(tracker, raw, sig, 5.0)
    assert pa.typing is True and pa.last_typing_at == 5.0

    raw.input_hash = "draft2"
    pa = _sweep(tracker, raw, sig, 10.0)
    assert pa.typing is True and pa.last_typing_at == 10.0

    pa = _sweep(tracker, raw, sig, 20.0)
    assert pa.typing is True and pa.last_typing_at == 20.0
    pa = _sweep(tracker, raw, sig, 25.0)
    assert pa.typing is False
    assert pa.last_typing_at == 20.0


def test_input_sent_at_when_box_empties_and_survives_until_next_send():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="")
    sig = _sig(raw, content_hash="same")
    assert _sweep(tracker, raw, sig, 0.0).input_sent_at is None

    raw.input_hash = "first draft"
    pa = _sweep(tracker, raw, sig, 5.0)
    assert pa.input_sent_at is None

    raw.input_hash = ""
    pa = _sweep(tracker, raw, sig, 10.0)
    assert pa.input_sent_at == 10.0
    assert pa.typing is False

    raw.input_hash = "second draft"
    pa = _sweep(tracker, raw, sig, 15.0)
    assert pa.input_sent_at == 10.0  # kept until the next send
    raw.input_hash = ""
    pa = _sweep(tracker, raw, sig, 20.0)
    assert pa.input_sent_at == 20.0


def test_input_sent_at_counts_one_shot_injected_text_without_typing():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw(command="opencode", content="same", input_hash="injected")
    sig = _sig(raw, content_hash="same")
    pa = _sweep(tracker, raw, sig, 0.0)
    assert pa.typing is False and pa.last_typing_at is None
    assert pa.input_sent_at is None

    raw.input_hash = ""
    pa = _sweep(tracker, raw, sig, 5.0)
    assert pa.typing is False and pa.last_typing_at is None
    assert pa.input_sent_at == 5.0



def _finish(tracker, raw, origins=None):
    """Work for 0..130 s (events), then quiet: returns the last attention."""
    pa = None
    for t in range(0, 131, 5):
        sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
        pa = tracker.update([(raw, sig)], float(t), None, origins)["devbox/%1"]
    return pa


def test_rule_a_automatic_instruction_finishes_grey():
    tracker = AttentionTracker(Params.for_sweep(5))
    pa = _finish(tracker, _raw(), {"devbox/%1": "automática"})
    assert pa.attention == ATT_NONE and pa.light == LIGHT_GREY
    assert tracker.pending_reviews() == {}


def test_rule_a_yours_or_unknown_finishes_amber_and_is_pending():
    for origins in ({"devbox/%1": "tuya"}, None):
        tracker = AttentionTracker(Params.for_sweep(5))
        pa = _finish(tracker, _raw(), origins)
        assert pa.attention == ATT_REVIEW and pa.light == LIGHT_AMBER
        assert tracker.pending_reviews() == {"devbox/%1": pa.finished_at}


def test_role_option_overrides_rule_a():
    raw = _raw()
    raw.role = "supervisado"
    tracker = AttentionTracker(Params.for_sweep(5))
    assert _finish(tracker, raw, {"devbox/%1": "automática"}).attention == ATT_REVIEW
    raw = _raw()
    raw.role = "silencioso"
    tracker = AttentionTracker(Params.for_sweep(5))
    assert _finish(tracker, raw, {"devbox/%1": "tuya"}).attention == ATT_NONE


def test_review_expires_after_one_hour_by_default():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw()
    pa = _finish(tracker, raw)
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    assert _sweep(tracker, raw, sig, pa.finished_at + 3599).attention == ATT_REVIEW
    assert _sweep(tracker, raw, sig, pa.finished_at + 3601).attention == ATT_NONE


def test_restored_review_survives_a_restart():
    tracker = AttentionTracker(Params.for_sweep(5))
    tracker.restore_reviews({"devbox/%1": 1000.0})
    raw = _raw()
    sig = _sig(raw, content_hash="same", category="agente")
    pa = _sweep(tracker, raw, sig, 1600.0)
    assert pa.attention == ATT_REVIEW and pa.light == LIGHT_AMBER
    assert pa.finished_at == 1000.0
    # Seen already: the restored finish stays grey.
    tracker = AttentionTracker(Params.for_sweep(5))
    tracker.restore_reviews({"devbox/%1": 1000.0})
    assert _sweep(tracker, raw, sig, 1600.0, {"devbox/%1": 1000.0}).attention == ATT_NONE
    # Too old: dropped.
    tracker = AttentionTracker(Params.for_sweep(5))
    tracker.restore_reviews({"devbox/%1": 1000.0})
    assert _sweep(tracker, raw, sig, 1000.0 + 3700).attention == ATT_NONE


def test_question_for_the_user_turns_red_until_seen():
    tracker = AttentionTracker(Params.for_sweep(5))
    raw = _raw()
    _finish(tracker, raw, {"devbox/%1": "automática"})
    sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"))
    asked = {"devbox/%1": 100.0}
    pa = tracker.update([(raw, sig)], 400.0, None, None, asked)["devbox/%1"]
    assert pa.attention == "te_necesita" and pa.reason == "te necesita: te hizo una pregunta"
    pa = tracker.update([(raw, sig)], 405.0, {"devbox/%1": 100.0}, None, asked)["devbox/%1"]
    assert pa.attention == ATT_NONE
    # The question goes away (the user answered): no red.
    pa = tracker.update([(raw, sig)], 410.0, None, None, {})["devbox/%1"]
    assert pa.attention != "te_necesita"


def test_supervised_role_makes_any_pane_reviewable():
    raw = _raw(command="bash")
    raw.role = "supervisado"
    tracker = AttentionTracker(Params.for_sweep(5))
    pa = None
    for t in range(0, 131, 5):
        sig = _sig(raw, content_hash="same", agent=_event(0, session_id="s"),
                   category="shell_inactiva")
        pa = _sweep(tracker, raw, sig, float(t))
    assert pa.attention == ATT_REVIEW
