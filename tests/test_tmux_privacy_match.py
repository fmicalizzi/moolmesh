"""Privacy matching modes, privacy-check diagnostic and its CLI output."""
import json
import sys

import pytest

import hub.cli as cli
import hub.config as config_module
import hub.mcp_server as mcp_server
import hub.tmux.store as store_module
from hub.config import HubConfig
from hub.tmux.model import (HostStatus, PaneRaw, PaneView, Phrase, Signals)
from hub.tmux.signals import (SignalTracker, is_private, privacy_report)
from hub.tmux.store import TmuxStore


def _raw(pid="%1", path="/tmp/acme/widget-services", command="claude",
         host="devbox", session="lab", window_name="w", pane_id=None,
         title="", window_id="@1"):
    return PaneRaw(host=host, session=session, window_index=0,
                   window_name=window_name, window_id=window_id,
                   pane_id=pane_id or pid, pane_index=0, pid=1,
                   command=command, path=path, title=title, active=True,
                   dead=False, window_activity=1000, width=80, height=24,
                   content="")


def _sig(project="widget-services"):
    return Signals(state="QUIETO", light="gris", reasons=[],
                   content_hash="h", changed_at=1000.0, project=project)


def _config_file(tmp_path, monkeypatch, text):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("path,terms,expected", [
    ("", ["acme"], False),
    ("/", ["acme"], False),
    ("/home/u/ACME/app", ["acme"], True),
    ("/home/u/ACME/app", ["ACME"], True),
    ("/home/u/globex/app", ["acme", "initech"], False),
    ("/home/u/globex/app", [], False),
    ("/home/u/globex/app", [""], False),
    ("/home/u/acme-tools/x", ["acme"], True),
    ("/home/u/myacme/x", ["acme"], True),
    ("/home/u/dev/acme", ["acme"], True),
    ("/home/u/dev/acme", [" dev "], False),
    ("/home/u/dev/acme", ["acme", ""], True),
])
def test_substring_default_is_identical_to_previous_behaviour(
        path, terms, expected):
    assert is_private(path, terms) is expected
    assert is_private(path, terms, "substring") is expected
    assert is_private(path, terms, "not-a-mode") is expected


def test_signal_tracker_default_matching_is_unchanged():
    raw = _raw("%1", "/home/u/dev/acme-tools/app")
    sig = SignalTracker(denylist=["acme"]).update([raw])["devbox/%1"]
    assert sig.private is True and sig.project == ""
    assert "oculto por privacidad" in sig.reasons


@pytest.mark.parametrize("path,terms,expected", [
    ("/home/u/dev/acme", ["acme"], True),
    ("/home/u/dev/acme/", ["acme"], True),
    ("/home/u/dev/acme/widgets", ["acme"], True),
    ("/home/u/dev/ACME", ["acme"], True),
    ("/home/u/dev/acme", [" ACME "], True),
    ("/home/u/dev/acme-tools", ["acme"], False),
    ("/home/u/dev/myacme", ["acme"], False),
    ("/home/u/dev/acme", ["acme-tools"], False),
    ("/home/u/dev/acme", ["dev/acme"], False),
    ("/home/u/dev/acme", [], False),
    ("/home/u/dev/acme", [""], False),
    ("/", ["acme"], False),
    ("", ["acme"], False),
    ("/home/u/dev/acme", ["globex", "acme"], True),
])
def test_segment_matches_whole_path_segments_only(path, terms, expected):
    assert is_private(path, terms, "segment") is expected


def test_segment_mode_in_signal_tracker_and_invalid_falls_back():
    raw = _raw("%1", "/home/u/dev/acme-tools/app")
    sig = SignalTracker(denylist=["acme"],
                        privacy_match="segment").update([raw])["devbox/%1"]
    assert sig.private is False and sig.project == "app"

    raw = _raw("%2", "/home/u/dev/acme/app")
    sig = SignalTracker(denylist=["acme"],
                        privacy_match="segment").update([raw])["devbox/%2"]
    assert sig.private is True and sig.project == ""
    assert "oculto por privacidad" in sig.reasons

    raw = _raw("%3", "/home/u/dev/acme-tools/app")
    sig = SignalTracker(denylist=["acme"],
                        privacy_match="bogus").update([raw])["devbox/%3"]
    assert sig.private is True


def test_privacy_report_counts_per_term_and_mode():
    paths = [
        "/Users/u/dev/acme/app",
        "/Users/u/dev/acme-tools/app",
        "/Users/u/work/globex/app",
        "",
    ]
    terms = ["acme", "globex", " ", ""]
    segment = privacy_report(paths, terms, "segment")
    assert segment == {
        "match": "segment",
        "panes": 4,
        "private": 2,
        "terms": [
            {"term": "acme", "panes": 1},
            {"term": "globex", "panes": 1},
        ],
    }
    substring = privacy_report(paths, terms)
    assert substring["match"] == "substring"
    assert substring["private"] == 3
    assert substring["terms"] == [
        {"term": "acme", "panes": 2},
        {"term": "globex", "panes": 1},
    ]
    assert privacy_report(paths, terms, "weird")["match"] == "substring"


def test_privacy_check_stored_snapshot_text_and_json_never_leaks(
        tmp_path, monkeypatch, capsys):
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    _config_file(tmp_path, monkeypatch, f'''[tmux]
privacy = "own"
privacy_terms = ["acme", "globex"]
privacy_file = "{empty}"
denylist_file = "{empty}"
privacy_match = "segment"
''')
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    store = TmuxStore(db)
    panes = [
        _raw("%1", "/Users/u/dev/acme/SECRET-PROJECT", command="COMMAND-ONE",
             window_name="WINDOW-ONE", session="SESSION-ONE",
             title="TITLE-ONE"),
        _raw("%2", "/Users/u/dev/acme-tools/SECRET-TOOLS",
             command="COMMAND-TWO", window_name="WINDOW-TWO",
             session="SESSION-TWO", title="TITLE-TWO", window_id="@2"),
        _raw("%3", "/Users/u/work/globex/SECRET-CLIENT",
             command="COMMAND-THREE", window_name="WINDOW-THREE",
             session="SESSION-THREE", title="TITLE-THREE", window_id="@3"),
    ]
    store.save_sweep(
        [HostStatus("HOST-ONE", True, "ok", "", scanned_at=1000.0)],
        [(raw, _sig()) for raw in panes], now=1000.0)
    store.close()

    leaks = ("/Users", "acme-tools", "SECRET-", "COMMAND-", "WINDOW-",
             "SESSION-", "TITLE-", "HOST-", "%1", "%2", "%3", "lab")

    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "privacy-check"])
    cli.main()
    out = capsys.readouterr().out
    assert "modo de privacidad: own" in out
    assert "modo de coincidencia: segment" in out
    assert "panes: 3 · privados: 2" in out
    assert "  acme: 1" in out and "  globex: 1" in out
    for leak in leaks:
        assert leak not in out

    monkeypatch.setattr(
        sys, "argv", ["mool", "tmux", "privacy-check", "--json"])
    cli.main()
    raw_out = capsys.readouterr().out
    doc = json.loads(raw_out)
    assert doc == {
        "privacy": "own",
        "match": "segment",
        "panes": 3,
        "private": 2,
        "terms": [{"term": "acme", "panes": 1},
                  {"term": "globex", "panes": 1}],
    }
    for leak in leaks:
        assert leak not in raw_out


def test_privacy_check_one_shot_collector_default_substring_no_leaks(
        tmp_path, monkeypatch, capsys):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    _config_file(tmp_path, monkeypatch,
                 f'[tmux]\ndenylist_file = "{deny}"\n')
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    import hub.tmux.collector as collector_module

    panes = [
        _raw("%1", "/Users/u/dev/acme-tools/SECRET-ONE",
             command="COMMAND-ONE", window_name="WINDOW-ONE",
             session="SESSION-ONE", title="TITLE-ONE"),
    ]
    monkeypatch.setattr(
        collector_module, "collect_local",
        lambda host, **kw: (HostStatus(host, True, "ok", "",
                                       scanned_at=1000.0), list(panes)))
    monkeypatch.setattr(
        sys, "argv", ["mool", "tmux", "privacy-check", "--json"])
    cli.main()
    raw_out = capsys.readouterr().out
    doc = json.loads(raw_out)
    assert doc == {
        "privacy": "shared",
        "match": "substring",
        "panes": 1,
        "private": 1,
        "terms": [{"term": "acme", "panes": 1}],
    }
    for leak in ("/Users", "acme-tools", "SECRET-", "COMMAND-", "WINDOW-",
                 "SESSION-", "TITLE-", "%1"):
        assert leak not in raw_out
    assert not db.exists()


def test_privacy_check_without_terms_reports_zero(tmp_path, monkeypatch,
                                                   capsys):
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    _config_file(tmp_path, monkeypatch, f'''[tmux]
privacy = "off"
privacy_file = "{empty}"
denylist_file = "{empty}"
''')
    db = tmp_path / "tmux.db"
    monkeypatch.setattr(store_module, "default_db_path", lambda: db)
    store = TmuxStore(db)
    store.save_sweep([HostStatus("devbox", True, "ok", "",
                                 scanned_at=1000.0)],
                     [(_raw("%1", "/Users/u/dev/acme/app"), _sig())],
                     now=1000.0)
    store.close()
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "privacy-check"])
    cli.main()
    out = capsys.readouterr().out
    assert "modo de privacidad: off" in out
    assert "modo de coincidencia: substring" in out
    assert "panes: 1 · privados: 0" in out
    assert "sin términos de privacidad" in out
    assert "/Users" not in out and "acme" not in out


def test_mcp_shared_privacy_respects_privacy_match(tmp_path, monkeypatch):
    deny = tmp_path / "deny.txt"
    deny.write_text("acme\n", encoding="utf-8")
    config = HubConfig(tmux_denylist_file=str(deny),
                       tmux_privacy_match="segment")
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    views = [
        PaneView(_raw("%1", "/home/u/dev/acme/app", window_id="@1"),
                 _sig(), Phrase("frase uno", generated_at=10.0)),
        PaneView(_raw("%2", "/home/u/dev/acme-tools/app", window_id="@2"),
                 _sig(), Phrase("frase dos", generated_at=10.0)),
    ]
    summaries = {"devbox/lab/@1": Phrase("resumen uno", generated_at=10.0),
                 "devbox/lab/@2": Phrase("resumen dos", generated_at=10.0)}
    mcp_server._apply_shared_tmux_privacy(views, summaries)
    assert views[0].signals.private is True
    assert views[0].signals.project == "" and views[0].phrase is None
    assert "devbox/lab/@1" not in summaries
    assert views[1].signals.private is False
    assert views[1].phrase is not None
    assert "devbox/lab/@2" in summaries
