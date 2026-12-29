"""Read-only tmux collection, local and over SSH.

Every query here is a read: ``list-panes`` and ``capture-pane`` only. Nothing
in this module writes to a pane, starts a session or kills anything.
"""
from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import time
from dataclasses import dataclass

from hub.log import get
from hub.tmux import screen
from hub.tmux.model import HostStatus, PaneRaw
from hub.tmux.patterns import load_patterns

log = get("tmux.collector")

LIST_FORMAT = "\t".join("#{%s}" % name for name in [
    "session_name", "window_index", "window_name", "window_id", "pane_id",
    "pane_index", "pane_top", "pane_left", "pane_pid", "pane_current_command",
    "pane_current_path", "pane_active", "pane_dead", "window_activity",
    "pane_width", "pane_height", "window_active", "session_attached",
    "@mool-role", "@rol", "pane_title",
])
_CLIENTS_FORMAT = "#{client_session}\t#{client_activity}"
_CLIENTS_MARKER = "@@MOOL-CLIENTS@@"

_CAPTURES_MARKER = "@@MOOL-CAPTURES@@"
_PANE_MARKER_PREFIX = "@@MOOL-PANE "
_PROCS_MARKER = "@@MOOL-PROCS@@"
_PS_ARGS = ["ps", "-eo", "pid=,ppid=,comm=,args="]
_ERROR_TAIL = ("no server running", "error connecting")

_INTERPRETERS = {"bash", "sh", "zsh", "python", "python3", "node"}
_MAX_PROCS = 20


@dataclass
class _Result:
    returncode: int
    stdout: str
    stderr: str


def _first_line(text: str, limit: int = 120) -> str:
    line = (text or "").strip().splitlines()
    return line[0].strip()[:limit] if line else ""


def _int_or_zero(value: str) -> int:
    try:
        return int((value or "").strip())
    except (TypeError, ValueError):
        return 0


def parse_client_activity(text: str) -> dict[str, int]:
    """Parse ``tmux list-clients -F '#{client_session}<TAB>#{client_activity}'``."""
    out: dict[str, int] = {}
    for line in (text or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        session = parts[0].strip()
        if not session:
            continue
        value = _int_or_zero(parts[1])
        if value > out.get(session, 0):
            out[session] = value
    return out


def parse_ps(text: str) -> list[tuple[int, int, str, str]]:
    """Parse ``ps -eo pid=,ppid=,comm=,args=`` into ``(pid, ppid, comm, args)``."""
    rows: list[tuple[int, int, str, str]] = []
    for line in (text or "").splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        comm = parts[2]
        args = parts[3] if len(parts) > 3 else ""
        rows.append((pid, ppid, comm, args))
    return rows


def _ps_row(row) -> tuple[int, int, str, str] | None:
    if isinstance(row, str):
        parsed = parse_ps(row)
        return parsed[0] if parsed else None
    if not isinstance(row, (tuple, list)) or len(row) < 3:
        return None
    try:
        pid = int(row[0])
        ppid = int(row[1])
    except (TypeError, ValueError):
        return None
    comm = str(row[2])
    args = str(row[3]) if len(row) > 3 else ""
    return pid, ppid, comm, args


def _script_basename(args: str, interpreter: str = "") -> str:
    """Basename of the script an interpreter command runs, if any."""
    try:
        tokens = shlex.split(args)
    except ValueError:
        tokens = args.split()
    if not tokens:
        return ""
    start = 1
    if interpreter:
        first = os.path.basename(tokens[0]).lower()
        if not (first == interpreter
                or os.path.splitext(first)[0] == interpreter
                or first.startswith(interpreter)):
            start = 0
    for token in tokens[start:]:
        if token in ("-c", "-m", "-e", "--eval"):
            return ""
        if token.startswith("-"):
            continue
        return os.path.basename(token)
    return ""


def descendant_procs(ps_rows, root_pid: int) -> list[str]:
    """Names of the processes below ``root_pid``: basenames, unique, max 20.

    For interpreters also the basename of the script they run is included;
    complete arguments never are.
    """
    children: dict[int, list[tuple[int, str, str]]] = {}
    for raw in ps_rows or ():
        row = _ps_row(raw)
        if row is None:
            continue
        pid, ppid, comm, args = row
        children.setdefault(ppid, []).append((pid, comm, args))
    names: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> bool:
        if name and name not in seen:
            seen.add(name)
            names.append(name)
            return len(names) >= _MAX_PROCS
        return False

    queue = [int(root_pid)]
    visited = {int(root_pid)}
    while queue and len(names) < _MAX_PROCS:
        parent = queue.pop(0)
        for child_pid, comm, args in children.get(parent, []):
            if child_pid in visited:
                continue
            visited.add(child_pid)
            base = os.path.basename(comm.strip()) or comm.strip()
            if add(base):
                return names
            if base.lower() in _INTERPRETERS:
                script = _script_basename(args, base.lower())
                if script and add(script):
                    return names
            queue.append(child_pid)
    return names


def descendant_proc_args(ps_rows, root_pid: int,
                         needles) -> list[str]:
    """Matched ``process_args`` substrings in descendant arguments.

    Only the configured needles are returned (unique, in order, max
    ``_MAX_PROCS``); complete argument strings are never kept.
    """
    pairs = [(str(needle), str(needle).lower())
             for needle in (needles or ()) if str(needle)]
    if not pairs:
        return []
    children: dict[int, list[tuple[int, str]]] = {}
    for raw in ps_rows or ():
        row = _ps_row(raw)
        if row is None:
            continue
        pid, ppid, _comm, args = row
        children.setdefault(ppid, []).append((pid, args))
    out: list[str] = []
    seen: set[str] = set()
    queue = [int(root_pid)]
    visited = {int(root_pid)}
    while queue and len(out) < _MAX_PROCS:
        parent = queue.pop(0)
        for child_pid, args in children.get(parent, []):
            if child_pid in visited:
                continue
            visited.add(child_pid)
            low = (args or "").lower()
            for needle, needle_low in pairs:
                if needle_low in low and needle not in seen:
                    seen.add(needle)
                    out.append(needle)
                    if len(out) >= _MAX_PROCS:
                        return out
            queue.append(child_pid)
    return out


def parse_list_panes(text: str, host: str) -> list[PaneRaw]:
    """Parse ``tmux list-panes -a -F LIST_FORMAT`` output into raw rows.

    A malformed line is skipped with a warning; the remaining rows survive.
    The title is the last field and split with ``maxsplit=20`` because it may
    contain tabs (the 21-field format carries ``@mool-role`` and ``@rol``
    before it).  Rows in the older 20-field format (without ``@rol``: label
    stays empty), the 19-field format (without either option), the 17-field
    format (without ``window_active``/``session_attached``) and the 15-field
    format (without positions either) are accepted with the missing values as
    ``""``/0/False.
    """
    panes: list[PaneRaw] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 20)
        role = ""
        role_label = ""
        if len(parts) == 21:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_top, pane_left, pane_pid, command, path,
             active, dead, activity, width, height, win_active,
             sess_attached, role, role_label, title) = parts
        elif len(parts) == 20:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_top, pane_left, pane_pid, command, path,
             active, dead, activity, width, height, win_active,
             sess_attached, role, title) = parts
        elif len(parts) == 19:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_top, pane_left, pane_pid, command, path,
             active, dead, activity, width, height, win_active,
             sess_attached, title) = parts
        elif len(parts) == 17:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_top, pane_left, pane_pid, command, path,
             active, dead, activity, width, height, title) = parts
            win_active, sess_attached = "0", "0"
        elif len(parts) == 15:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_pid, command, path, active, dead, activity,
             width, height, title) = parts
            pane_top = pane_left = "0"
            win_active, sess_attached = "0", "0"
        else:
            log.warning("list-panes: línea con %d campos, se salta", len(parts))
            continue
        try:
            panes.append(PaneRaw(
                host=host,
                session=session,
                window_index=int(window_index),
                window_name=window_name,
                window_id=window_id,
                pane_id=pane_id,
                pane_index=int(pane_index),
                pane_top=_int_or_zero(pane_top),
                pane_left=_int_or_zero(pane_left),
                pid=int(pane_pid),
                command=command,
                path=path,
                title=title,
                active=bool(int(active or "0")),
                dead=bool(int(dead or "0")),
                window_activity=int(activity or "0"),
                width=int(width or "0"),
                height=int(height or "0"),
                content="",
                window_active=bool(_int_or_zero(win_active)),
                session_attached=_int_or_zero(sess_attached),
                role=role.strip().lower(),
                role_label=role_label.strip(),
            ))
        except ValueError:
            log.warning("list-panes: línea mal formada (%s), se salta", pane_id)
    return panes


def _input_hash(capture: str) -> str:
    typed = screen.typed_text(capture)
    if not typed:
        return ""
    return hashlib.sha1(typed.encode("utf-8", "replace")).hexdigest()


def capture_args(pane_id: str, lines: int) -> list[str]:
    return ["tmux", "capture-pane", "-p", "-J", "-e", "-t", pane_id,
            "-S", f"-{lines}"]


def collect_local(host: str, lines: int = 300,
                  runner=subprocess.run,
                  patterns=None) -> tuple[HostStatus, list[PaneRaw]]:
    """Collect the local machine's panes and captured screens."""
    now = time.time()
    args = ["tmux", "list-panes", "-a", "-F", LIST_FORMAT]
    try:
        result = runner(args, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return HostStatus(host, True, "sin tmux", scanned_at=now), []
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("list-panes local falló: %s", exc)
        return HostStatus(host, True, "sin sesiones", error=str(exc)[:120],
                          scanned_at=now), []
    if result.returncode != 0:
        stderr = result.stderr or ""
        low = stderr.lower()
        if "command not found" in low:
            return HostStatus(host, True, "sin tmux", scanned_at=now), []
        return HostStatus(host, True, "sin sesiones", error=_first_line(stderr),
                          scanned_at=now), []
    panes = parse_list_panes(result.stdout or "", host)
    if panes:
        rows = _local_ps(runner)
        if rows:
            pats = patterns if patterns is not None else load_patterns()
            needles = pats.process_arg_needles()
            for pane in panes:
                pane.procs = descendant_procs(rows, pane.pid)
                pane.proc_args = descendant_proc_args(
                    rows, pane.pid, needles)
        clients = _local_clients(runner)
        for pane in panes:
            pane.client_activity = clients.get(pane.session, 0)
    for pane in panes:
        try:
            cap = runner(capture_args(pane.pane_id, lines), capture_output=True,
                         text=True, timeout=10)
            if cap.returncode == 0:
                capture = cap.stdout or ""
                pane.content = screen.normalize(capture)
                pane.input_hash = _input_hash(capture)
            else:
                log.warning("capture-pane local falló en %s (rc=%d)",
                            pane.pane_id, cap.returncode)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("capture-pane local falló en %s: %s", pane.pane_id, exc)
    return HostStatus(host, True, "ok", scanned_at=now), panes


def _local_clients(runner) -> dict[str, int]:
    try:
        result = runner(["tmux", "list-clients", "-F", _CLIENTS_FORMAT],
                        capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("list-clients local falló: %s", exc)
        return {}
    if result.returncode != 0:
        return {}
    return parse_client_activity(result.stdout or "")


def _local_ps(runner) -> list[tuple[int, int, str, str]]:
    try:
        result = runner(_PS_ARGS, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("ps local falló: %s", exc)
        return []
    if result.returncode != 0:
        log.warning("ps local falló (rc=%d)", result.returncode)
        return []
    return parse_ps(result.stdout or "")


def remote_script(lines: int) -> str:
    """One POSIX ``sh`` script that lists panes and captures each one."""
    formatted = LIST_FORMAT.replace("'", "'\\''")
    return (
        'PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"; export PATH; '
        f"tmux list-panes -a -F '{formatted}'; "
        f"printf '%s\\n' '{_CAPTURES_MARKER}'; "
        "tmux list-panes -a -F '#{pane_id}' | while IFS= read -r pane; do "
        f"printf '@@MOOL-PANE %s@@\\n' \"$pane\"; "
        f"tmux capture-pane -p -J -e -t \"$pane\" -S -{int(lines)}; "
        "done; "
        f"printf '%s\\n' '{_PROCS_MARKER}'; "
        f"ps -eo pid=,ppid=,comm=,args=; printf '%s\\n' '{_CLIENTS_MARKER}'; "
        "tmux list-clients -F '#{client_session}\t#{client_activity}' "
        "2>/dev/null || true"
    )


def parse_remote_output(text: str, host: str,
                        patterns=None) -> list[PaneRaw]:
    """Inverse of :func:`remote_script`."""
    lines = (text or "").splitlines()
    header: list[str] = []
    captures: dict[str, list[str]] = {}
    idx = 0
    while idx < len(lines) and lines[idx] != _CAPTURES_MARKER:
        header.append(lines[idx])
        idx += 1
    panes = parse_list_panes("\n".join(header), host)
    idx += 1
    current: str | None = None
    in_procs = False
    in_clients = False
    procs_lines: list[str] = []
    clients_lines: list[str] = []
    while idx < len(lines):
        line = lines[idx]
        if line == _PROCS_MARKER:
            in_procs, in_clients, current = True, False, None
        elif line == _CLIENTS_MARKER:
            in_procs, in_clients, current = False, True, None
        elif line.startswith(_PANE_MARKER_PREFIX) and line.endswith("@@"):
            in_procs = in_clients = False
            current = line[len(_PANE_MARKER_PREFIX):-2]
            captures.setdefault(current, [])
        elif in_procs:
            procs_lines.append(line)
        elif in_clients:
            clients_lines.append(line)
        elif current is not None:
            captures[current].append(line)
        idx += 1
    ps_rows = parse_ps("\n".join(procs_lines))
    clients = parse_client_activity("\n".join(clients_lines))
    pats = patterns if patterns is not None else load_patterns()
    needles = pats.process_arg_needles()
    for pane in panes:
        chunk = captures.get(pane.pane_id)
        if chunk is not None:
            capture = "\n".join(chunk)
            pane.content = screen.normalize(capture)
            pane.input_hash = _input_hash(capture)
        if ps_rows:
            pane.procs = descendant_procs(ps_rows, pane.pid)
            pane.proc_args = descendant_proc_args(ps_rows, pane.pid, needles)
        pane.client_activity = clients.get(pane.session, 0)
    return panes


def collect_remote(host: str, lines: int = 300,
                   ssh_options: list[str] | None = None,
                   runner=subprocess.run, timeout: float = 20,
                   patterns=None
                   ) -> tuple[HostStatus, list[PaneRaw]]:
    """Collect a remote host's panes through one read-only SSH command."""
    now = time.time()
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
           *(ssh_options or []), host,
           "sh -c " + shlex.quote(remote_script(lines))]
    try:
        result = runner(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return HostStatus(host, False, "sin conexión",
                          error=_first_line(stderr) or "timeout", scanned_at=now), []
    except OSError as exc:
        return HostStatus(host, False, "sin conexión", error=str(exc)[:120],
                          scanned_at=now), []
    stderr = result.stderr or ""
    low = stderr.lower()
    if result.returncode == 255:
        return HostStatus(host, False, "sin conexión",
                          error=_first_line(stderr), scanned_at=now), []
    if result.returncode != 0:
        if any(tail in low for tail in _ERROR_TAIL):
            return HostStatus(host, False, "sin sesiones", scanned_at=now), []
        if "tmux: not found" in low or "command not found" in low:
            return HostStatus(host, False, "sin tmux", scanned_at=now), []
        return HostStatus(host, False, "sin sesiones", error=_first_line(stderr),
                          scanned_at=now), []
    if "no server running" in low or "error connecting" in low:
        return HostStatus(host, False, "sin sesiones", scanned_at=now), []
    panes = parse_remote_output(result.stdout or "", host, patterns=patterns)
    if not panes:
        return HostStatus(host, False, "sin sesiones", scanned_at=now), []
    return HostStatus(host, False, "ok", scanned_at=now), panes
