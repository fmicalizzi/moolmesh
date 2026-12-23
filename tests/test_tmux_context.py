"""hub.tmux.context: clean, build and tail_lines."""
from hub.tmux.context import AGENT_SECTION, build, clean, tail_lines
from hub.tmux.redact import REDACTED


def test_clean_strips_borders_ornaments_and_extra_spaces():
    raw = ("╭────────────╮\n"
           "│ hola    mundo   │\n"
           "├────────────┤\n"
           "│                            │\n"
           "\n"
           "\n"
           "│ error en línea 12  │\n"
           "╰────────────╯\n")
    assert clean(raw) == " hola  mundo\n\n error en línea 12"


def test_clean_removes_ornament_only_lines_and_keeps_content():
    raw = "a\n───\n▀▄█■⬝\n┌─┐\nb\n"
    assert clean(raw) == "a\nb"


def test_build_keeps_tail_and_redacts():
    long_content = "x" * 100 + "\nAPI_KEY=supersecret"
    out = build(long_content, max_chars=40)
    assert len(out) <= 40
    assert "supersecret" not in out
    assert "API_KEY=" not in out or REDACTED in out


def test_build_redacts_before_cutting():
    content = "sk-AbCdEf0123456789_-XYZ \n" + "y" * 100
    out = build(content, max_chars=20)
    assert "sk-AbCd" not in out
    assert out == "y" * 20


def test_build_adds_agent_section_with_its_own_limit():
    out = build("pantalla", agent_text="hola\nBearer abcdefgh12345678\n" + "z" * 80,
                max_chars=100, agent_max_chars=30)
    assert "pantalla\n" + AGENT_SECTION in out
    assert "abcdefgh12345678" not in out
    assert len(out.split(AGENT_SECTION)[1].strip()) <= 30


def test_build_redacts_after_joining():
    out = build("API_KEY=mysecret", agent_text="sk-AbCdEf0123456789_-XYZ")
    assert "mysecret" not in out
    assert "sk-AbCd" not in out
    assert out.count(REDACTED) == 2


def test_tail_lines_returns_last_redacted_lines():
    content = "\n".join(["│línea 1│", "│KEY=secret│", "│línea 3│", "│línea 4│"])
    assert tail_lines(content, 3) == ["KEY=[REDACTADO]", "línea 3", "línea 4"]
    assert tail_lines(content, 0) == []
    assert len(tail_lines(content, 40)) == 4
