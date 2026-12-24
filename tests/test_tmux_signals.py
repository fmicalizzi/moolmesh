"""hub.tmux.signals: detectors, lights, privacy and pane tracking."""
import hashlib
import time

from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            STATE_ACTIVE, STATE_DEAD, STATE_ERROR, STATE_IDLE,
                            STATE_STUCK, STATE_WAITING, AgentLink, PaneRaw)
from hub.tmux.patterns import load_patterns
from hub.tmux.signals import (SignalTracker, bottom, fingerprint, is_private,
                              load_denylist)


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _raw(pid="%1", command="bash", path="/tmp/acme/widget-services",
         content="", dead=False, activity=0, host="devbox"):
    return PaneRaw(host=host, session="lab", window_index=0, window_name="w",
                   window_id="@1", pane_id=pid, pane_index=0, pid=1,
                   command=command, path=path, title="", active=True, dead=dead,
                   window_activity=activity, width=80, height=24, content=content)


def test_bottom_takes_last_non_empty_lines():
    text = "\n".join([f"line{i}" for i in range(20)] + ["", "   ", ""])
    lines = bottom(text, 5)
    assert lines == [f"line{i}" for i in range(15, 20)]
    assert bottom("", 5) == []


def test_agent_and_shell_sets_come_from_the_registry():
    patterns = load_patterns()
    assert {"claude", "opencode", "codex", "pi", "agy"} <= patterns.agent_commands
    assert {"bash", "zsh", "sh"} <= set(patterns.shells)


def test_dead_pane_is_red():
    tracker = SignalTracker(clock=Clock(1000))
    sig = tracker.update([_raw(dead=True)])["devbox/%1"]
    assert sig.state == STATE_DEAD and sig.light == LIGHT_RED
    assert "proceso terminado" in sig.reasons


def test_waiting_beats_active():
    tracker = SignalTracker(clock=Clock(1000))
    content = "esc to interrupt\nDo you want to proceed?\nAllow once"
    sig = tracker.update([_raw(command="claude", content=content)])["devbox/%1"]
    assert sig.state == STATE_WAITING and sig.light == LIGHT_RED
    assert "pide permiso" in sig.reasons
    for phrase in ("Permission required", "(y/n)", "[y/N]", "[Y/n]"):
        sig = SignalTracker(clock=Clock(1000)).update(
            [_raw(command="claude", content=phrase)])["devbox/%1"]
        assert sig.state == STATE_WAITING and sig.light == LIGHT_RED
    sig = SignalTracker(clock=Clock(1000)).update(
        [_raw(command="bash", content="[y/N]")])["devbox/%1"]
    assert sig.state == STATE_WAITING and sig.light == LIGHT_RED


def test_active_and_stuck_after_600_seconds():
    clock = Clock(1000)
    tracker = SignalTracker(stuck_after=600, clock=clock)
    content = "working...\nESC to interrupt"
    first = tracker.update([_raw(content=content)])["devbox/%1"]
    assert first.state == STATE_ACTIVE and first.light == LIGHT_GREEN
    assert "trabajando" in first.reasons
    assert first.changed_at == 0.0

    clock.now = 1599
    still = tracker.update([_raw(content=content)])["devbox/%1"]
    assert still.state == STATE_ACTIVE and still.light == LIGHT_GREEN

    clock.now = 1600
    stuck = tracker.update([_raw(content=content)])["devbox/%1"]
    assert stuck.state == STATE_STUCK and stuck.light == LIGHT_RED
    assert "sin cambios hace 10 min" in stuck.reasons


def test_error_only_for_shell_and_last_six_lines():
    tracker = SignalTracker(clock=Clock(1000))
    content = "Traceback (most recent call last)\nValueError: bad"
    sig = tracker.update([_raw(command="bash", content=content)])["devbox/%1"]
    assert sig.state == STATE_ERROR and sig.light == LIGHT_RED
    assert "error al final" in sig.reasons

    sig = tracker.update([_raw(
        command="claude", content="error: failed")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER

    old_error = "\n".join(["command not found"] + [f"ok {i}" for i in range(6)])
    sig = tracker.update([_raw(command="zsh", content=old_error)])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_GREY
    for line in ("  OSError: x", "error: nope", "FAILED tests", "Segmentation fault"):
        sig = SignalTracker(clock=Clock(1000)).update(
            [_raw(command="sh", content=line)])["devbox/%1"]
        assert sig.state == STATE_ERROR, line


def test_quiet_agent_amber_then_grey_after_idle_agent_after():
    clock = Clock(1000)
    tracker = SignalTracker(idle_agent_after=7200, clock=clock)
    sig = tracker.update([_raw(command="claude", content="done")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER
    assert "terminó, espera instrucción" in sig.reasons
    clock.now = 8199
    sig = tracker.update([_raw(command="claude", content="done")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER
    clock.now = 8200
    sig = tracker.update([_raw(command="claude", content="done")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_GREY


def test_quiet_non_shell_command_green_then_amber_on_silence():
    clock = Clock(1000)
    tracker = SignalTracker(silent_after=600, clock=clock)
    sig = tracker.update([_raw(command="python3", content="tick")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_GREEN
    assert "trabajando" in sig.reasons
    clock.now = 1600
    sig = tracker.update([_raw(command="python3", content="tick")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER
    assert "sin salida hace 10 min" in sig.reasons


def test_quiet_shell_is_grey_and_first_view_changed_at_is_unknown():
    clock = Clock(2000)
    tracker = SignalTracker(clock=clock)
    sig = tracker.update([_raw(command="bash", content="$ ", activity=1500)])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_GREY
    assert sig.changed_at == 0.0
    assert sig.content_hash == fingerprint("$ ") == hashlib.sha1(b"$ ").hexdigest()


def test_hash_change_resets_changed_at_and_forgets_gone_panes():
    clock = Clock(3000)
    tracker = SignalTracker(stuck_after=600, clock=clock)
    raw = _raw(content="a")
    tracker.update([raw])
    clock.now = 3300
    changed = tracker.update([_raw(content="b")])["devbox/%1"]
    assert changed.changed_at == 3300
    clock.now = 3600
    same = tracker.update([_raw(content="b")])["devbox/%1"]
    assert same.changed_at == 3300
    tracker.update([])
    clock.now = 5000
    back = tracker.update([_raw(content="b", activity=4000)])["devbox/%1"]
    assert back.changed_at == 0.0


def test_project_name_privacy_and_masking():
    tracker = SignalTracker(clock=Clock(1000), denylist=["acme"])
    sig = tracker.update([_raw(path="/Users/u/work/acme/secret")])["devbox/%1"]
    assert sig.private is True and sig.project == ""
    assert "oculto por privacidad" in sig.reasons

    tracker = SignalTracker(clock=Clock(1000), hide_project_names=True)
    sig = tracker.update([_raw(path="/Users/u/work/widget-services")])["devbox/%1"]
    assert sig.project.startswith("hidden:") and sig.private is False

    tracker = SignalTracker(clock=Clock(1000))
    sig = tracker.update([_raw(path="/Users/u/work/globex/")])["devbox/%1"]
    assert sig.project == "globex"


def test_is_private_and_load_denylist(tmp_path):
    assert is_private("/home/u/ACME/app", ["acme"]) is True
    assert is_private("/home/u/globex/app", ["acme", "initech"]) is False
    assert is_private("/home/u/globex/app", []) is False
    assert load_denylist(tmp_path / "missing.txt") == []
    path = tmp_path / "deny.txt"
    path.write_text("# comment\n  acme  \n\n globex\n# other\n", encoding="utf-8")
    assert load_denylist(path) == ["acme", "globex"]


def test_agents_are_attached_by_pane_id():
    link = AgentLink(provider="claude", session_id="s1", name="n", status="busy")
    tracker = SignalTracker(clock=Clock(1000))
    out = tracker.update([_raw(pid="%5"), _raw(pid="%6")], {"%5": link})
    assert out["devbox/%5"].agent == link
    assert out["devbox/%6"].agent is None


def test_fingerprint_ignores_spinners_clocks_counters_and_percentages():
    base = "✻ Working on tests\n12:34 loading 37%\n7m 47s elapsed\n1.2k tokens\n↓ 3.4k"
    variants = [
        "✶ Working on tests\n12:35 loading 38%\n7m 48s elapsed\n1.3k tokens\n↓ 3.5k",
        "⠋ Working on tests\n12:34:56 loading 41%\n1h 2m elapsed\n12345 tokens\n↓ 4.1k",
        "· Working on tests\n09:05 loading 9%\n(12s) elapsed\n1.2k tokens\n↓ 3.4k",
    ]
    for variant in variants:
        assert fingerprint(base) == fingerprint(variant)
    assert fingerprint(base) != fingerprint("Working on tests different")


def test_provider_field_comes_from_the_agent_pattern():
    tracker = SignalTracker(clock=Clock(1000))
    raw = _raw(command="2.1.348")
    raw.procs = ["claude"]
    sig = tracker.update([raw])["devbox/%1"]
    assert sig.provider == "claude"
    assert tracker.update([_raw(command="bash")])["devbox/%1"].provider == ""
    assert SignalTracker(clock=Clock(1000)).update(
        [_raw(command="cursor-agent")])["devbox/%1"].provider == "cursor"
    assert SignalTracker(clock=Clock(1000)).update(
        [_raw(command="agy")])["devbox/%1"].provider == "antigravity"


def test_unchanged_since_tracks_first_seen_of_current_screen():
    clock = Clock(1000)
    tracker = SignalTracker(clock=clock)
    first = tracker.update([_raw(content="same")])["devbox/%1"]
    assert first.changed_at == 0.0
    assert first.unchanged_since == 1000
    clock.now = 1300
    same = tracker.update([_raw(content="same")])["devbox/%1"]
    assert same.changed_at == 0.0
    assert same.unchanged_since == 1000
    clock.now = 1500
    changed = tracker.update([_raw(content="new")])["devbox/%1"]
    assert changed.changed_at == 1500
    assert changed.unchanged_since == 1500


def test_fingerprint_spinner_only_as_first_symbol_and_duration_variants():
    assert fingerprint("Línea normal · con punto") == fingerprint(
        "Línea normal · con punto")
    assert fingerprint("· estado") == fingerprint("✻ estado")
    assert fingerprint("estado · al medio") != fingerprint("estado ✻ al medio")
    assert fingerprint("terminó en 45s") == fingerprint("terminó en (12s)")
    assert fingerprint("progreso 100% listo") != fingerprint("progreso listo")
