"""`mool tmux demo`: fake tmux session with no real tmux and no personal data."""
import os
import shutil
import socket
import sys
from pathlib import Path

import pytest

import hub.cli as cli
import hub.tmux.demo as demo


class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Runner:
    def __init__(self, has_session=1, fail_on=None):
        self.has_session = has_session
        self.fail_on = fail_on
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        if cmd[1] == "has-session":
            return _Result(self.has_session)
        if self.fail_on and self.fail_on in cmd:
            return _Result(1, stderr="fallo")
        return _Result(0)


def _create(tmp_path, monkeypatch, has_session=1, htop=False):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    runner = _Runner(has_session)
    if htop:
        which = lambda name: "/usr/bin/htop" if name == "htop" else None
    else:
        which = lambda name: None
    directory = demo.create_demo(runner=runner, which=which)
    return runner, directory


def _send_map(runner):
    sends = {}
    for call in runner.calls:
        if call[1] == "send-keys":
            assert call[2] == "-t" and call[-1] == "C-m"
            sends[call[3]] = call[4]
    return sends


def test_demo_creates_session_windows_panes_and_fake_commands(tmp_path, monkeypatch):
    runner, directory = _create(tmp_path, monkeypatch)
    calls = runner.calls
    assert calls[0] == ["tmux", "has-session", "-t", "mool-demo"]
    for call in calls:
        assert call[0] == "tmux"

    new_session = next(c for c in calls if c[1] == "new-session")
    assert new_session[:7] == [
        "tmux", "new-session", "-d", "-s", "mool-demo", "-n", "agentes"]
    new_windows = [c for c in calls if c[1] == "new-window"]
    assert [c[c.index("-n") + 1] for c in new_windows] == ["build", "sistema"]
    for call in new_windows:
        assert call[call.index("-t") + 1] == "mool-demo"

    splits = [c[c.index("-t") + 1] for c in calls if c[1] == "split-window"]
    assert splits == [
        "mool-demo:agentes", "mool-demo:agentes",
        "mool-demo:build", "mool-demo:sistema"]

    sends = _send_map(runner)
    assert set(sends) == {
        "mool-demo:agentes.0", "mool-demo:agentes.1",
        "mool-demo:agentes.2", "mool-demo:build.0",
        "mool-demo:sistema.0", "mool-demo:sistema.1"}
    assert Path(sends["mool-demo:agentes.0"]).name == "fake-agent-work.sh"
    assert Path(sends["mool-demo:agentes.1"]).name == "fake-agent-ask.sh"
    assert Path(sends["mool-demo:agentes.2"]).name == "fake-agent-done.sh"
    assert Path(sends["mool-demo:build.0"]).name == "fake-build.sh"
    assert sends["mool-demo:sistema.0"] == "top"
    serve_name = Path(sends["mool-demo:sistema.1"]).name
    assert "serve" in serve_name
    assert directory.is_dir()
    for call in calls:
        if "-c" in call:
            assert call[call.index("-c") + 1] == str(directory)
    assert not any(c[1] == "kill-session" for c in calls)


def test_demo_prefers_htop_when_available(tmp_path, monkeypatch):
    runner, _ = _create(tmp_path, monkeypatch, htop=True)
    sends = _send_map(runner)
    assert sends["mool-demo:sistema.0"] == "htop"


def test_demo_does_not_overwrite_existing_session(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    runner = _Runner(has_session=0)
    with pytest.raises(demo.DemoError, match="ya existe"):
        demo.create_demo(runner=runner, which=lambda name: None)
    assert runner.calls == [["tmux", "has-session", "-t", "mool-demo"]]
    assert list(tmp_path.iterdir()) == []


def test_demo_stop_kills_only_the_demo_session():
    runner = _Runner(has_session=1)
    assert demo.stop_demo(runner=runner) is True
    assert runner.calls == [["tmux", "kill-session", "-t", "mool-demo"]]


def test_demo_stop_reports_failure():
    runner = _Runner(fail_on="kill-session")
    assert demo.stop_demo(runner=runner) is False


def test_demo_scripts_are_executable_and_generic(tmp_path, monkeypatch):
    _, directory = _create(tmp_path, monkeypatch)
    files = sorted(path.name for path in directory.iterdir())
    assert files == sorted(demo.SCRIPT_FILES)
    bodies = []
    for path in directory.iterdir():
        assert path.stat().st_mode & 0o111, path.name
        assert os.access(path, os.X_OK)
        text = path.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash\n")
        bodies.append(text)
    joined = "\n".join(bodies)

    host = socket.gethostname()
    home = str(Path.home())
    for forbidden in (host, home, "$HOME", "~/", "/Users/", "/home/"):
        assert forbidden not in joined, f"script leaked {forbidden!r}"
    for network in ("curl", "wget", "http://", "https://", "ssh ", "nc "):
        assert network not in joined, f"script uses {network!r}"

    work = (directory / "fake-agent-work.sh").read_text(encoding="utf-8")
    assert "esc to interrupt" in work
    assert "⠋" in work and "⠙" in work and "sleep 1" in work

    ask = (directory / "fake-agent-ask.sh").read_text(encoding="utf-8")
    assert "Do you want to proceed?" in ask
    assert "❯ 1. Yes" in ask

    done = (directory / "fake-agent-done.sh").read_text(encoding="utf-8")
    assert "❯ " in done and "-le 20" in done and "sleep 1" in done

    build = (directory / "fake-build.sh").read_text(encoding="utf-8")
    assert "Error:" in build and "FAILED" in build

    serve = (directory / "fake-serve.sh").read_text(encoding="utf-8")
    assert "serve:" in serve and "sleep 2" in serve


def test_demo_cli_without_tmux_exits_one(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "demo"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "tmux no está instalado" in (captured.out + captured.err)


def test_demo_cli_prints_how_to_view_and_delete(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(
        shutil, "which",
        lambda name: "/usr/bin/tmux" if name == "tmux" else None)
    monkeypatch.setattr(demo, "create_demo", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "demo"])
    cli.main()
    out = capsys.readouterr().out
    for needle in ("mool tmux serve", "/tmux", "tmux attach -t mool-demo",
                   "mool tmux demo --stop"):
        assert needle in out, f"missing {needle!r}"


def test_demo_cli_stop(monkeypatch, capsys):
    monkeypatch.setattr(
        shutil, "which",
        lambda name: "/usr/bin/tmux" if name == "tmux" else None)
    called = {}
    monkeypatch.setattr(demo, "stop_demo",
                        lambda: called.setdefault("stopped", True))
    monkeypatch.setattr(sys, "argv", ["mool", "tmux", "demo", "--stop"])
    cli.main()
    assert called == {"stopped": True}
    assert "borrada" in capsys.readouterr().out


def test_demo_marks_the_finishing_agent_as_supervised(tmp_path, monkeypatch):
    runner, _ = _create(tmp_path, monkeypatch)
    roles = [c for c in runner.calls if c[1] == "set-option"]
    assert roles == [["tmux", "set-option", "-p", "-t", "mool-demo:agentes.2",
                      "@mool-role", "supervisado"]]


def test_stop_removes_the_demo_script_folder(tmp_path, monkeypatch):
    runner, directory = _create(tmp_path, monkeypatch)
    other = tmp_path / "mool-demo-keep"
    other.mkdir()
    (other / "notes.txt").write_text("x")
    assert demo.stop_demo(runner=_Runner()) is True
    assert not directory.exists() and other.exists()
