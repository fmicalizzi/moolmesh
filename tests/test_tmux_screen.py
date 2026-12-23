"""hub.tmux.screen: ANSI stripping and Claude's grey suggestion."""
from hub.tmux.screen import normalize


def test_grey_suggestion_alone_leaves_bare_prompt():
    raw = "\x1b[32m❯\x1b[0m \x1b[2mcreate a feature\x1b[0m"
    assert normalize(raw) == "❯"


def test_typed_text_plus_suggestion_is_marked_without_suggestion():
    raw = "\x1b[32m❯\x1b[0m fix the bug\x1b[2m and run tests\x1b[0m"
    assert normalize(raw) == "❯ [texto escrito sin enviar] fix the bug"


def test_nbsp_after_prompt_and_around_typed_text_is_dropped():
    assert normalize("❯\xa0run\xa0now\xa0") == (
        "❯ [texto escrito sin enviar] runnow")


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
    from hub.tmux.screen import normalize
    raw = "│ \x1b[1m❯\x1b[0m\xa0\x1b[2mrun the tests\x1b[0m"
    assert normalize(raw) == "❯"
    typed = "│ ❯\xa0fix acme\x1b[2m and push\x1b[0m"
    assert normalize(typed) == "❯ [texto escrito sin enviar] fix acme"
