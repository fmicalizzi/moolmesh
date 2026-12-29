"""hub.tmux.collector: list-panes parsing, local and remote collection."""
import subprocess
from types import SimpleNamespace

import pytest

from hub.tmux.collector import (LIST_FORMAT, capture_args,
                                parse_client_activity, collect_local,
                                collect_remote, descendant_procs, parse_list_panes,
                                parse_ps, parse_remote_output, remote_script)


def _res(rc=0, out="", err=""):
    return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


class FakeRunner:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _row(session="lab", widx=0, wname="work", wid="@1", pid="%1", pidx=0,
         ppid=100, cmd="bash", path="/tmp/acme", active=1, dead=0,
         activity=1000, width=80, height=24, title="title", top=0, left=0,
         wactive=0, attached=0, role="", rol=""):
    return "\t".join(str(x) for x in (
        session, widx, wname, wid, pid, pidx, top, left, ppid, cmd, path,
        active, dead, activity, width, height, wactive, attached, role, rol,
        title))


def test_list_format_order_and_title_last():
    fields = LIST_FORMAT.split("\t")
    assert fields[0] == "#{session_name}" and fields[-1] == "#{pane_title}"
    assert fields[4] == "#{pane_id}" and len(fields) == 21
    assert fields[6] == "#{pane_top}" and fields[7] == "#{pane_left}"
    assert fields[16] == "#{window_active}"
    assert fields[17] == "#{session_attached}"
    assert fields[18] == "#{@mool-role}"
    assert fields[19] == "#{@rol}"
    assert all(f.startswith("#{") and f.endswith("}") for f in fields)


def test_parse_list_panes_keeps_tab_in_title_and_skips_broken_line():
    good = _row(pid="%7", title="one\ttwo\tthree", top=20, left=80,
                wactive=1, attached=2, role="Supervisado", rol="W1 · T-07")
    broken = "\t".join(["lab", "not-int", "w", "@1", "%8", "0", "1", "bash",
                        "/tmp", "1", "0", "1", "80", "24", "t"])
    panes = parse_list_panes("\n".join([good, "", broken]) + "\n", "devbox")
    assert len(panes) == 1
    raw = panes[0]
    assert raw.host == "devbox"
    assert raw.pane_id == "%7" and raw.title == "one\ttwo\tthree"
    assert raw.pane_top == 20 and raw.pane_left == 80
    assert raw.window_active is True and raw.session_attached == 2
    assert raw.role == "supervisado" and raw.role_label == "W1 · T-07"
    assert raw.active is True and raw.dead is False
    assert raw.window_activity == 1000 and raw.content == ""


def test_parse_list_panes_old_formats_default_new_fields():
    previous = "\t".join(["lab", "0", "work", "@1", "%1", "0", "10", "20",
                          "100", "bash", "/tmp/acme", "1", "0", "1000",
                          "80", "24", "title"])
    legacy = "\t".join(["lab", "0", "work", "@1", "%2", "0", "100", "bash",
                        "/tmp/acme", "1", "0", "1000", "80", "24", "title"])
    old_with_role = "\t".join(["lab", "0", "work", "@1", "%4", "0", "10",
                               "20", "100", "bash", "/tmp/acme", "1", "0",
                               "1000", "80", "24", "0", "0", "silencioso",
                               "title"])
    bad = _row(pid="%3", top="abc", left="", wactive="x", attached="y")
    panes = parse_list_panes(
        "\n".join([previous, legacy, bad, old_with_role]), "devbox")
    assert [p.pane_id for p in panes] == ["%1", "%2", "%3", "%4"]
    assert [(p.pane_top, p.pane_left) for p in panes] == [
        (10, 20), (0, 0), (0, 0), (10, 20)]
    assert [(p.window_active, p.session_attached) for p in panes] == [
        (False, 0), (False, 0), (False, 0), (False, 0)]
    assert [p.role for p in panes] == ["", "", "", "silencioso"]
    assert [p.role_label for p in panes] == ["", "", "", ""]


def test_parse_list_panes_reads_optional_role_label():
    row = _row(pid="%1", role="Auto", rol="  META-ORQUESTADOR (dueño)  ")
    pane = parse_list_panes(row, "devbox")[0]
    assert pane.role == "auto"
    assert pane.role_label == "META-ORQUESTADOR (dueño)"
    assert parse_list_panes(_row(pid="%2"), "devbox")[0].role_label == ""


def test_parse_client_activity_takes_max_per_session():
    text = "lab\t500\nother\t20\nlab\t900\n\nbad\tzzz\n\nplain\n"
    assert parse_client_activity(text) == {"lab": 900, "other": 20}
    assert parse_client_activity("") == {}


def test_capture_args_exact():
    assert capture_args("%3", 250) == [
        "tmux", "capture-pane", "-p", "-J", "-e", "-t", "%3", "-S", "-250"]


def _ps(*rows):
    return "\n".join(rows)


def test_collect_local_ok_and_failed_capture_keeps_going():
    runner = FakeRunner([
        _res(out=_row(pid="%1") + "\n" + _row(pid="%2") + "\n"),
        _res(out=_ps("200 100 bash /bin/bash",
                     "201 200 opencode opencode --model x")),
        _res(out="lab\t700\nlab\t900\n"),
        _res(out="screen one"),
        _res(rc=1, err="capture failed"),
    ])
    status, panes = collect_local("devbox", lines=50, runner=runner)
    assert status.status == "ok" and status.local is True and status.scanned_at > 0
    assert [p.content for p in panes] == ["screen one", ""]
    assert panes[0].procs == ["bash", "opencode"]
    assert panes[0].client_activity == 900 and panes[1].client_activity == 900
    assert runner.calls[1][0] == ["ps", "-eo", "pid=,ppid=,comm=,args="]
    assert runner.calls[2][0] == ["tmux", "list-clients", "-F",
                                  "#{client_session}\t#{client_activity}"]
    assert runner.calls[3][0] == ["tmux", "capture-pane", "-p", "-J", "-e",
                                  "-t", "%1", "-S", "-50"]
    assert runner.calls[0][1] == {"capture_output": True, "text": True, "timeout": 10}


def test_collect_local_without_tmux_and_without_sessions():
    status, panes = collect_local("devbox", runner=FakeRunner([FileNotFoundError()]))
    assert status.status == "sin tmux" and panes == []
    for message in ("no server running on /tmp/tmux-501/default",
                    "error connecting to /tmp/tmux-501/default"):
        status, panes = collect_local(
            "devbox", runner=FakeRunner([_res(rc=1, err=message)]))
        assert status.status == "sin sesiones" and panes == []


def test_remote_script_is_read_only_and_parses_back():
    script = remote_script(120)
    assert "/opt/homebrew/bin:/usr/local/bin" in script
    assert "list-panes" in script and "capture-pane" in script
    assert "@@MOOL-CAPTURES@@" in script and "@@MOOL-PANE" in script
    assert " -S -120" in script
    assert "capture-pane -p -J -e" in script
    for forbidden in ("send-keys", "kill", "new-session", "new ", "set-option"):
        assert forbidden not in script
    assert "@@MOOL-PROCS@@" in script
    assert "ps -eo pid=,ppid=,comm=,args=" in script
    assert "@@MOOL-CLIENTS@@" in script and "list-clients" in script
    assert "client_session}\t#{client_activity}" in script
    output = "\n".join([_row(pid="%1", title="a\tb"),
                        _row(pid="%2", ppid=101),
                        "@@MOOL-CAPTURES@@",
                        "@@MOOL-PANE %1@@", "line1", "line2",
                        "@@MOOL-PANE %2@@", "other",
                        "@@MOOL-PROCS@@",
                        "200 100 bash /bin/bash",
                        "201 200 python3 /usr/local/bin/worker-status.py --x",
                        "300 101 node /app/monitor.sh",
                        "@@MOOL-CLIENTS@@",
                        "lab\t1700000000\nother\t10"])
    panes = parse_remote_output(output, "far")
    assert [p.pane_id for p in panes] == ["%1", "%2"]
    assert panes[0].content == "line1\nline2"
    assert panes[1].content == "other"
    assert panes[0].title == "a\tb"
    assert panes[0].procs == ["bash", "python3", "worker-status.py"]
    assert panes[1].procs == ["node", "monitor.sh"]
    assert panes[0].client_activity == 1700000000
    assert panes[1].client_activity == 1700000000


def test_collect_local_normalizes_colours_and_grey_suggestion():
    runner = FakeRunner([
        _res(out=_row(pid="%1") + "\n"),
        _res(out=""),
        _res(out=""),
        _res(out="\x1b[32m❯\x1b[0m \x1b[2msuggested\x1b[0m\n\x1b[1mready\x1b[0m"),
    ])
    status, panes = collect_local("devbox", runner=runner)
    assert status.status == "ok"
    assert panes[0].content == "❯\nready"
    assert panes[0].input_hash == ""


def test_collect_local_hashes_typed_text_without_storing_it():
    import hashlib

    raw = "\x1b[32m❯\x1b[0m fix the bug\x1b[2m and tests\x1b[0m\nready"
    runner = FakeRunner([
        _res(out=_row(pid="%1") + "\n"),
        _res(out=""),
        _res(out=""),
        _res(out=raw),
    ])
    status, panes = collect_local("devbox", runner=runner)
    assert status.status == "ok"
    pane = panes[0]
    assert pane.content == "❯\nready"
    assert "fix the bug" not in pane.content
    assert pane.input_hash == hashlib.sha1(b"fix the bug").hexdigest()


def test_parse_remote_output_normalizes_capture():
    import hashlib

    output = "\n".join([_row(pid="%1"), "@@MOOL-CAPTURES@@",
                        "@@MOOL-PANE %1@@",
                        "\x1b[32m❯\x1b[0m\xa0secret draft\x1b[2m grey\x1b[0m",
                        "\x1b[33mwarn\x1b[0m"])
    panes = parse_remote_output(output, "far")
    assert panes[0].content == "❯\nwarn"
    assert "secret draft" not in panes[0].content
    assert panes[0].input_hash == hashlib.sha1(b"secret draft").hexdigest()


def test_parse_ps_and_descendant_procs_tree():
    rows = parse_ps(_ps(
        "100 1 bash /bin/bash",
        "200 100 bash /bin/bash",
        "201 100 python3 /usr/bin/python3",
        "202 201 python3 /usr/bin/python3 /opt/bin/worker-status.py --loop",
        "300 200 opencode opencode --model x",
        "301 200 opencode opencode --model y",
        "400 201 bash bash -c 'echo secret-args'",
        "500 100 node node /srv/app/monitor.sh",
    ))
    names = descendant_procs(rows, 100)
    assert names == ["bash", "python3", "node", "monitor.sh",
                     "opencode", "worker-status.py"]
    assert all("secret-args" not in name and "/" not in name and " " not in name
               for name in names)


def test_descendant_procs_accepts_string_rows_and_caps_at_twenty():
    names = descendant_procs(["2 1 worker /bin/worker"] + [
        f"{pid} 2 p{pid} /bin/p{pid}" for pid in range(3, 40)], 1)
    assert names[0] == "worker"
    assert len(names) == 20
    assert len(set(names)) == 20


def test_descendant_procs_skips_inline_code_and_keeps_order():
    rows = [
        "10 1 bash bash -c echo_should_not_show",
        "11 1 python3 python3 -m http.server",
        "12 1 node node -e console.log(1)",
        "13 1 bash bash /opt/tools/monitor.sh --every 5",
        "14 1 bash bash /opt/tools/monitor.sh",
    ]
    assert descendant_procs(rows, 1) == ["bash", "python3", "node", "monitor.sh"]


def test_collect_remote_success_and_command_shape():
    output = "\n".join([_row(pid="%1"), "@@MOOL-CAPTURES@@",
                        "@@MOOL-PANE %1@@", "agent working"])
    runner = FakeRunner([_res(out=output)])
    status, panes = collect_remote("far", lines=40, ssh_options=["-p", "2222"],
                                   runner=runner)
    argv = runner.calls[0][0]
    assert argv[:8] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                        "-p", "2222", "far"]
    assert argv[8].startswith("sh -c ")
    assert "list-panes" in argv[8] and "capture-pane" in argv[8]
    assert "capture-pane -p -J -e" in argv[8]
    assert status.status == "ok" and status.local is False
    assert panes[0].host == "far" and panes[0].content == "agent working"


def test_collect_remote_host_statuses():
    long_err = "ssh: " + "x" * 300 + "\nsecond line"
    status, panes = collect_remote(
        "far", runner=FakeRunner([_res(rc=255, err=long_err)]))
    assert status.status == "sin conexión" and panes == []
    assert len(status.error) <= 120 and "list-panes" not in status.error

    status, _ = collect_remote(
        "far", runner=FakeRunner([subprocess.TimeoutExpired("ssh", 20)]))
    assert status.status == "sin conexión" and status.error == "timeout"

    status, _ = collect_remote("far", runner=FakeRunner([OSError("boom")]))
    assert status.status == "sin conexión"

    status, panes = collect_remote(
        "far", runner=FakeRunner([_res(rc=1, err="no server running on x")]))
    assert status.status == "sin sesiones" and panes == []

    status, _ = collect_remote(
        "far", runner=FakeRunner([_res(rc=127, err="sh: tmux: not found")]))
    assert status.status == "sin tmux"

    status, panes = collect_remote(
        "far", runner=FakeRunner([_res(out="")]))
    assert status.status == "sin sesiones" and panes == []

    status, _ = collect_remote(
        "far", runner=FakeRunner([_res(rc=1, err="ssh: command not found")]))
    assert status.status == "sin tmux"


@pytest.mark.parametrize("field", ["send-keys", "kill", "new-session"])
def test_remote_script_has_no_write_commands(field):
    assert field not in remote_script(300)


def test_parse_list_panes_reads_the_user_role_option():
    panes = parse_list_panes(_row(pid="%3", role="Silencioso") + "\n"
                             + _row(pid="%4") + "\n", "devbox")
    assert [p.role for p in panes] == ["silencioso", ""]
