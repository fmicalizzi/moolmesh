"""Read-only tmux collection, local and over SSH.

Every query here is a read: ``list-panes`` and ``capture-pane`` only. Nothing
in this module writes to a pane, starts a session or kills anything.
"""
from __future__ import annotations

import shlex
import subprocess
import time
from dataclasses import dataclass

from hub.log import get
from hub.tmux import screen
from hub.tmux.model import HostStatus, PaneRaw

log = get("tmux.collector")

LIST_FORMAT = "\t".join("#{%s}" % name for name in [
    "session_name", "window_index", "window_name", "window_id", "pane_id",
    "pane_index", "pane_top", "pane_left", "pane_pid", "pane_current_command",
    "pane_current_path", "pane_active", "pane_dead", "window_activity",
    "pane_width", "pane_height", "pane_title",
])

_CAPTURES_MARKER = "@@MOOL-CAPTURES@@"
_PANE_MARKER_PREFIX = "@@MOOL-PANE "
_ERROR_TAIL = ("no server running", "error connecting")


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


def parse_list_panes(text: str, host: str) -> list[PaneRaw]:
    """Parse ``tmux list-panes -a -F LIST_FORMAT`` output into raw rows.

    A malformed line is skipped with a warning; the remaining rows survive.
    The title is the last field and split with ``maxsplit=16`` because it may
    contain tabs.  Rows in the older 15-field format (without ``pane_top`` and
    ``pane_left``) are accepted with both positions set to 0.
    """
    panes: list[PaneRaw] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 16)
        if len(parts) == 17:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_top, pane_left, pane_pid, command, path,
             active, dead, activity, width, height, title) = parts
        elif len(parts) == 15:
            (session, window_index, window_name, window_id, pane_id,
             pane_index, pane_pid, command, path, active, dead, activity,
             width, height, title) = parts
            pane_top = pane_left = "0"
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
            ))
        except ValueError:
            log.warning("list-panes: línea mal formada (%s), se salta", pane_id)
    return panes


def capture_args(pane_id: str, lines: int) -> list[str]:
    return ["tmux", "capture-pane", "-p", "-J", "-e", "-t", pane_id,
            "-S", f"-{lines}"]


def collect_local(host: str, lines: int = 300,
                  runner=subprocess.run) -> tuple[HostStatus, list[PaneRaw]]:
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
    for pane in panes:
        try:
            cap = runner(capture_args(pane.pane_id, lines), capture_output=True,
                         text=True, timeout=10)
            if cap.returncode == 0:
                pane.content = screen.normalize(cap.stdout or "")
            else:
                log.warning("capture-pane local falló en %s (rc=%d)",
                            pane.pane_id, cap.returncode)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("capture-pane local falló en %s: %s", pane.pane_id, exc)
    return HostStatus(host, True, "ok", scanned_at=now), panes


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
        "done"
    )


def parse_remote_output(text: str, host: str) -> list[PaneRaw]:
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
    while idx < len(lines):
        line = lines[idx]
        if line.startswith(_PANE_MARKER_PREFIX) and line.endswith("@@"):
            current = line[len(_PANE_MARKER_PREFIX):-2]
            captures.setdefault(current, [])
        elif current is not None:
            captures[current].append(line)
        idx += 1
    for pane in panes:
        chunk = captures.get(pane.pane_id)
        if chunk is not None:
            pane.content = screen.normalize("\n".join(chunk))
    return panes


def collect_remote(host: str, lines: int = 300,
                   ssh_options: list[str] | None = None,
                   runner=subprocess.run, timeout: float = 20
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
    panes = parse_remote_output(result.stdout or "", host)
    if not panes:
        return HostStatus(host, False, "sin sesiones", scanned_at=now), []
    return HostStatus(host, False, "ok", scanned_at=now), panes
