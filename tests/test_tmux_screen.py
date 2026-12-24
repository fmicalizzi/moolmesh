"""hub.tmux.screen: ANSI stripping and Claude's grey suggestion."""
from hub.tmux.screen import normalize, typed_text


def test_grey_suggestion_alone_leaves_bare_prompt():
    raw = "\x1b[32m❯\x1b[0m \x1b[2mcreate a feature\x1b[0m"
    assert normalize(raw) == "❯"


def test_typed_text_plus_suggestion_is_marked_without_suggestion():
    raw = "\x1b[32m❯\x1b[0m fix the bug\x1b[2m and run tests\x1b[0m"
    assert normalize(raw) == "❯ [texto escrito sin enviar]"
    assert "fix the bug" not in normalize(raw)
    assert typed_text(raw) == "fix the bug"


def test_nbsp_after_prompt_and_around_typed_text_is_dropped():
    assert normalize("❯\xa0run\xa0now\xa0") == (
        "❯ [texto escrito sin enviar]")
    assert typed_text("❯\xa0run\xa0now\xa0") == "runnow"


def test_nbsp_only_after_prompt_leaves_bare_prompt():
    assert normalize("❯\xa0\xa0") == "❯"


def test_normal_colours_are_stripped_from_other_lines():
    raw = "\x1b[1;34mhello\x1b[0m \x1b[33mworld\x1b[0m\nplain"
    assert normalize(raw) == "hello world\nplain"


def test_prompt_in_the_middle_is_not_an_input_line():
    assert normalize("prefix ❯ middle") == "prefix ❯ middle"
    assert normalize("\x1b[31mprefix ❯ mid\x1b[0m") == "prefix ❯ mid"
    assert normalize("note ❯ leading space") == "note ❯ leading space"


def test_dim_code_on_non_input_line_is_removed_without_cutting_text():
    raw = "info \x1b[2mdimmed\x1b[0m tail"
    assert normalize(raw) == "info dimmed tail"


def test_osc_and_control_characters_are_removed():
    raw = "a\x1b]0;title\x07b\x0e\x0fc\x1bMd"
    assert normalize(raw) == "abcd"


def test_input_line_inside_a_box_border():
    from hub.tmux.screen import normalize, typed_text
    raw = "│ \x1b[1m❯\x1b[0m\xa0\x1b[2mrun the tests\x1b[0m"
    assert normalize(raw) == "❯"
    typed = "│ ❯\xa0fix acme\x1b[2m and push\x1b[0m"
    assert normalize(typed) == "❯ [texto escrito sin enviar]"
    assert typed_text(typed) == "fix acme"


def _opencode_box(content_lines, status="claude · claude-sonnet-4"):
    bg = "\x1b[48;2;30;30;30m"
    reset = "\x1b[0m"
    lines = []
    for line in content_lines:
        lines.append(f"{bg}┃{reset} {line}" if line else f"{bg}┃{reset}")
    lines.append(f"{bg}┃ {status}{reset}")
    lines.append("╹▀▀▀▀▀▀▀▀▀▀")
    return "\n".join(lines)


def test_typed_text_opencode_empty_and_grey_placeholder():
    empty = _opencode_box([""])
    assert typed_text(empty) == ""
    assert normalize(empty) == "┃\n┃ claude · claude-sonnet-4\n╹▀▀▀▀▀▀▀▀▀▀"

    dim = _opencode_box(["\x1b[2mAsk anything…\x1b[0m"])
    assert typed_text(dim) == ""
    gray = _opencode_box(["\x1b[38;2;128;128;128mAsk anything…\x1b[0m"])
    assert typed_text(gray) == ""
    assert "Ask anything" not in normalize(gray)


def test_typed_text_opencode_written_multiline_and_not_in_normalize():
    raw = _opencode_box(["fix the bug", "and run the tests"])
    assert typed_text(raw) == "fix the bug\nand run the tests"
    plain = normalize(raw)
    assert "fix the bug" not in plain and "and run the tests" not in plain
    assert plain.count("[texto escrito sin enviar]") == 2
    assert "claude · claude-sonnet-4" in plain


def test_typed_text_opencode_ignores_transcript_box_char_above():
    transcript = "┃ another transcript line\nnormal output\n"
    raw = transcript + _opencode_box(["real input"])
    assert typed_text(raw) == "real input"
    only_transcript = "┃ old line\nnormal output\n"
    assert typed_text(only_transcript) == ""


def test_typed_text_claude_placeholder_only_is_empty():
    raw = "│ \x1b[1m❯\x1b[0m\xa0\x1b[2mrun the tests\x1b[0m"
    assert typed_text(raw) == ""
    assert normalize(raw) == "❯"


def test_only_the_last_prompt_line_is_the_input_box():
    from hub.tmux import screen
    capture = "❯ run the widget tests\nall green\n❯ draft text\x1b[2m suggestion"
    out = screen.normalize(capture).split("\n")
    assert out[0] == "❯ run the widget tests"
    assert out[-1] == f"❯ {screen.UNSENT_MARK}"
    assert screen.typed_text(capture) == "draft text"
