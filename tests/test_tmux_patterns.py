"""hub.tmux.patterns: TOML registry, merge rules, fallback and packaging."""
import logging
import re
from importlib import resources

from hub.tmux.category import categorize
from hub.tmux.collector import descendant_proc_args
from hub.tmux.model import (CAT_AGENT, CAT_FLOW_MONITOR, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, LIGHT_AMBER, STATE_IDLE,
                            PaneRaw)
from hub.tmux.patterns import clear_cache, load_patterns
from hub.tmux.signals import SignalTracker


class Clock:
    def __call__(self):
        return 1000.0


def _raw(command, content="", proc_args=(), procs=(), title=""):
    raw = PaneRaw(host="devbox", session="lab", window_index=0,
                  window_name="w", window_id="@1", pane_id="%1", pane_index=0,
                  pid=1, command=command, path="/tmp/acme", title=title,
                  active=True, dead=False, window_activity=0, width=80,
                  height=24, content=content)
    raw.procs = list(procs)
    raw.proc_args = list(proc_args)
    return raw


def _reset_cache():
    clear_cache()


def test_default_toml_parses_and_validates():
    _reset_cache()
    pats = load_patterns("/nonexistent/tmux-patterns.toml")
    assert set(pats.agents) >= {
        "claude", "opencode", "codex", "gemini", "qwen", "pi",
        "cursor-agent", "agy"}
    assert "agy" in pats.agents["agy"].commands
    assert "antigravity" in pats.agents["agy"].commands
    verified = {name for name, agent in pats.agents.items()
                if agent.verificado}
    assert verified == {"claude", "opencode"}
    assert {"monitor", "status", "dashboard", "watch"} <= set(
        pats.categories.flow_words)
    assert "centinela" not in pats.categories.flow_words
    assert "estado" not in pats.categories.flow_words
    assert {"bash", "zsh", "sh", "fish", "dash"} <= set(pats.shells)
    assert pats.shell_error and pats.general_needs_you
    assert pats.agents["claude"].needs_you


def test_user_file_replaces_lists_and_extra_appends(tmp_path):
    _reset_cache()
    path = tmp_path / "patterns.toml"
    path.write_text("""
[agents.claude]
working = ['REPLACED']

[agents.codex]
needs_you_extra = ['EXTRA']

[categories]
flow_words_extra = ["centinela"]
""", encoding="utf-8")
    pats = load_patterns(path)
    claude = pats.agents["claude"]
    assert [p.pattern for p in claude.working] == ["REPLACED"]
    codex_default = load_patterns("/nonexistent/x").agents["codex"]
    assert [p.pattern for p in pats.agents["codex"].needs_you] == (
        [p.pattern for p in codex_default.needs_you] + ["EXTRA"])
    assert "centinela" in pats.categories.flow_words
    assert "monitor" in pats.categories.flow_words


def test_invalid_toml_falls_back_to_defaults_with_warning(tmp_path, caplog):
    _reset_cache()
    path = tmp_path / "broken.toml"
    path.write_text("[agents.claude\nneeds_you = [", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="hub.tmux.patterns"):
        pats = load_patterns(path)
    assert pats.agents["claude"].needs_you
    assert any("patrones de usuario" in rec.message
               for rec in caplog.records)


def test_invalid_regex_falls_back_to_defaults_with_warning(tmp_path, caplog):
    _reset_cache()
    path = tmp_path / "badregex.toml"
    path.write_text("[agents.claude]\nneeds_you = ['(']\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="hub.tmux.patterns"):
        pats = load_patterns(path)
    default = load_patterns("/nonexistent/y")
    assert [p.pattern for p in pats.agents["claude"].needs_you] == [
        p.pattern for p in default.agents["claude"].needs_you]
    assert any("regex inválida" in rec.message for rec in caplog.records)


def test_node_running_codex_is_an_agent_by_process_args():
    _reset_cache()
    pats = load_patterns("/nonexistent/z")
    assert pats.find_agent("node", [], ["/codex"]).name == "codex"
    assert categorize("node", [], "", proc_args=["/codex"],
                      patterns=pats) == CAT_AGENT
    rows = ["200 1 node node /srv/app/node_modules/@openai/codex/bin/codex.js --fast"]
    matches = descendant_proc_args(rows, 1, pats.process_arg_needles())
    assert "/codex" in matches and "@openai/codex" in matches
    assert all("--fast" not in item and "node_modules" not in item
               for item in matches)
    sig = SignalTracker(clock=Clock(), patterns=pats).update(
        [_raw("node", proc_args=["/codex"])])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER


def test_agy_is_an_agent_and_antigravity_alias():
    pats = load_patterns("/nonexistent/agy")
    assert categorize("agy", [], "", patterns=pats) == CAT_AGENT
    assert categorize("antigravity", [], "", patterns=pats) == CAT_AGENT
    assert pats.find_agent("agy").name == "agy"
    sig = SignalTracker(clock=Clock(), patterns=pats).update(
        [_raw("agy")])["devbox/%1"]
    assert sig.state == STATE_IDLE and sig.light == LIGHT_AMBER


def test_centinela_flow_word_is_not_default_but_user_can_add_it(tmp_path):
    _reset_cache()
    default = load_patterns("/nonexistent/no-user")
    assert categorize("bash", ["bash", "centinela.sh"], "",
                      patterns=default) != CAT_FLOW_MONITOR
    assert categorize("bash", [], "centinela del flujo",
                      patterns=default) == CAT_SHELL_IDLE
    assert categorize("bash", ["bash", "centinela.sh"], "",
                      patterns=default) == CAT_SHELL_RUNNING

    path = tmp_path / "user.toml"
    path.write_text('[categories]\nflow_words_extra = ["centinela"]\n',
                    encoding="utf-8")
    custom = load_patterns(path)
    assert categorize("bash", ["bash", "centinela.sh"], "",
                      patterns=custom) == CAT_FLOW_MONITOR
    assert categorize("bash", [], "centinela del flujo",
                      patterns=custom) == CAT_FLOW_MONITOR


def test_agent_patterns_apply_in_addition_to_general():
    pats = load_patterns("/nonexistent/general")
    tracker = SignalTracker(clock=Clock(), patterns=pats)
    for command, content in (("claude", "Do you want to proceed?"),
                             ("bash", "[y/N]")):
        sig = tracker.update([_raw(command, content=content)])["devbox/%1"]
        assert sig.state == "ESPERA" and sig.light == "rojo", content
    sig = tracker.update([_raw("bash", content="Permission required")])[
        "devbox/%1"]
    assert sig.state != "ESPERA"


def test_patterns_file_is_packaged_via_importlib_resources():
    text = resources.files("hub.tmux").joinpath(
        "patterns_default.toml").read_text(encoding="utf-8")
    assert "[agents.claude]" in text and "[shell]" in text
    assert "[categories]" in text


def test_user_shell_error_replaces_default():
    _reset_cache()
    pats = load_patterns("/nonexistent/shell")
    assert any(p.search("command not found") for p in pats.shell_error)
    assert not any(isinstance(p, re.Pattern) and p.pattern == ""
                   for p in pats.general_needs_you)
