"""CLI entry point for MoolMesh."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from hub.colors import green, yellow, red, dim, bold
from hub.config import exclusions_of
from hub.discovery import ProjectDiscovery


def _configure_stdio_encoding() -> None:
    """Fuerza stdout/stderr a UTF-8 en Windows.

    La consola por defecto de Windows usa cp1252, que no puede codificar
    caracteres no-ASCII (p.ej. el '→' del texto de ayuda) y hace crashear el
    CLI con UnicodeEncodeError. errors="replace" garantiza que nunca crashee
    aunque la consola no soporte el glifo. Ver issue #31.
    """
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def cmd_dashboard(args: argparse.Namespace) -> None:
    """Start the dashboard in the foreground.

    Exit codes: 0 after a graceful stop (Ctrl+C; a supervised
    ``mool daemon start`` also shuts down cleanly on SIGTERM); 1 when the
    dashboard could not start — port taken, another MoolMesh already on the
    port, or no free port after the interactive retries (#55).

    A port passed with ``--port`` (or a supervised run) is fixed: if it is
    taken the command fails instead of silently moving to the next port.
    """
    from hub.daemon import _is_supervised
    from hub.dashboard.server import DashboardServer, DashboardStartError
    from hub.log import setup

    setup(level=getattr(args, "log_level", "INFO"))

    providers = None
    if args.providers:
        providers = [p.strip() for p in args.providers.split(",")]

    port = args.port if args.port is not None else 5200
    server = DashboardServer(
        host=args.host,
        port=port,
        project_filter=args.project,
        providers=providers,
        fixed_port=args.port is not None or _is_supervised(),
        harvest=not getattr(args, "no_harvest", False),
    )
    try:
        server.start()
    except DashboardStartError as exc:
        print(red(f"Error: dashboard did not start: {exc}"), file=sys.stderr)
        sys.exit(1)


def _print_supervisor_warning(action: str) -> None:
    print(yellow("This MoolMesh was started by a process supervisor (systemd)."))
    print(dim(f"  Prefer: systemctl --user {action} moolmesh — doing it from here"))
    print(dim("  can leave the unit out of sync (or the supervisor may revive it)."))


def _report_daemon_failure(exc: Exception) -> None:
    from hub.daemon import LOG_FILE, log_tail
    print(red(f"Error: daemon did not start: {exc}"), file=sys.stderr)
    print(dim(f"  Logs → {LOG_FILE}"), file=sys.stderr)
    for line in log_tail().splitlines():
        print(dim(f"  | {line}"), file=sys.stderr)


def _launch_daemon(args: argparse.Namespace, *, restarted: bool) -> None:
    """Start (or restart) the daemon, or run it in the foreground.

    Exit codes: 0 on success or after a supervised foreground run stops
    gracefully; 1 when the start fails — a supervised/foreground bind error,
    or a background child that never answers /health (#55, #55b).
    """
    from hub.daemon import (
        daemonize, wait_for_daemon_ready, DaemonStartError, _is_supervised, LOG_FILE,
        SLOW_START_NOTICE, START_SLOW_TIMEOUT,
    )
    from hub.dashboard.server import DashboardStartError

    providers = None
    if args.providers:
        providers = [p.strip() for p in args.providers.split(",")]

    port = args.port if args.port is not None else 5200
    foreground = getattr(args, "foreground", False) or _is_supervised()
    fixed_port = args.port is not None or foreground
    no_harvest = bool(getattr(args, "no_harvest", False))

    if foreground:
        verb = "restarting" if restarted else "starting"
        print(green(f"MoolMesh daemon {verb} in the foreground (PID {os.getpid()})"))
        print(f"  Dashboard → http://{args.host}:{port}")
        print(dim("  Logs → stderr (foreground mode)"))
        try:
            daemonize(
                host=args.host,
                port=port,
                project_filter=getattr(args, "project", None),
                providers=providers,
                foreground=True,
                fixed_port=fixed_port,
                no_harvest=no_harvest,
            )
        except DashboardStartError as exc:
            print(red(f"Error: dashboard did not start: {exc}"), file=sys.stderr)
            sys.exit(1)
        print(dim("MoolMesh daemon stopped"))
        return

    try:
        pid = daemonize(
            host=args.host,
            port=port,
            project_filter=getattr(args, "project", None),
            providers=providers,
            fixed_port=True,
            no_harvest=no_harvest,
        )
        wait_for_daemon_ready(
            pid, args.host, port,
            on_slow=lambda: print(dim(f"  PID {pid} {SLOW_START_NOTICE} "
                                      f"(waiting up to {START_SLOW_TIMEOUT:g}s)")),
        )
    except DaemonStartError as exc:
        _report_daemon_failure(exc)
        sys.exit(1)

    verb = "restarted" if restarted else "started"
    print(green(f"MoolMesh daemon {verb} (PID {pid})"))
    print(f"  Dashboard → http://{args.host}:{port}")
    print(dim(f"  Logs → {LOG_FILE}"))


def cmd_daemon(args: argparse.Namespace) -> None:
    """Manage the background dashboard daemon.

    ``start``/``restart`` exit 1 when the daemon cannot start: a supervised
    or foreground bind error, or a background child that never answers
    /health within the start window (#55, #55b). ``stop`` waits until the
    PID is gone and exits 1 if it is still shutting down after the timeout;
    ``start`` waits out a daemon that is shutting down instead of reporting
    it as running (#96), and waits for one that is still starting (#111).
    ``status`` never blocks.
    """
    from hub.daemon import (
        stop_daemon, daemon_status, read_pid, _pid_is_supervised,
        DaemonStopTimeout,
    )

    match args.daemon_command:
        case "install":
            raise SystemExit(cmd_daemon_install(args))

        case "uninstall":
            raise SystemExit(cmd_daemon_uninstall(args))

        case "start" | "stop" | "restart" if _autostart_delegates(args):
            raise SystemExit(_delegate_to_supervisor(args))

        case "start":
            port = args.port if args.port is not None else 5200
            code = _check_existing_for_start(args.host, port)
            if code == 0:
                return
            if code is not None:
                raise SystemExit(code)
            _launch_daemon(args, restarted=False)

        case "stop":
            pid = read_pid()
            if pid and _pid_is_supervised(pid):
                _print_supervisor_warning("stop")
            try:
                stopped = stop_daemon()
            except DaemonStopTimeout as exc:
                _print_still_shutting_down(exc.pid, exc.timeout)
                raise SystemExit(1)
            if stopped:
                print(green("MoolMesh daemon stopped"))
            else:
                print(yellow("No daemon running"))

        case "restart":
            info = daemon_status()
            if info:
                if _pid_is_supervised(info["pid"]):
                    _print_supervisor_warning("restart")
                try:
                    stop_daemon()
                except DaemonStopTimeout as exc:
                    _print_still_shutting_down(exc.pid, exc.timeout)
                    raise SystemExit(1)
                print(dim("Stopped previous daemon"))
                import time
                time.sleep(0.5)

            _launch_daemon(args, restarted=True)

        case "status":
            # Exit 1 when a watcher is degraded (dead/stalled) — documented in
            # the subcommand help and _print_daemon_status (#65).
            code = _print_daemon_status()
            if code:
                raise SystemExit(code)

        case _:
            print("Uso: mool daemon {start|stop|status|restart|install|uninstall}")


def _print_still_shutting_down(pid: int, timeout: float) -> None:
    print(red(f"Error: MoolMesh daemon (PID {pid}) is still shutting down "
              f"after {timeout:g}s"), file=sys.stderr)
    print(dim(f"  Check again with: mool daemon status — or end it: kill {pid}"),
          file=sys.stderr)


def _check_existing_for_start(host: str, port: int) -> int | None:
    """What ``start`` does about a daemon PID that is already alive (#96, #111).

    None: nothing is running (or the old daemon exited while we waited) — go
    on and start. 0: a daemon answers ``/health`` — "already running". 1: the
    PID stayed alive without serving past the wait.

    A live PID whose ``/health`` is down is either shutting down — a stop was
    requested for it (``stop_requested``) — or still starting, e.g. running a
    migration backup. A start is waited for with ``wait_until_serving`` and
    answers "already running" once it serves; a shutdown is waited out up to
    ``STOP_TIMEOUT`` so we never answer "already running" for a process that
    is about to exit and leave nothing behind (#96).
    """
    from hub.daemon import (
        read_pid, daemon_serves, wait_out_shutdown, wait_out_start,
        stop_requested, STOP_TIMEOUT, SLOW_START_NOTICE, START_SLOW_TIMEOUT,
    )
    pid = read_pid()
    if not pid:
        return None
    if daemon_serves(pid, host, port):
        print(yellow(f"MoolMesh daemon already running (PID {pid})"))
        return 0
    if not stop_requested(pid):
        print(dim(f"  Daemon PID {pid} is starting (not answering on port {port} "
                  f"yet); waiting for it"))

        def on_slow() -> None:
            print(dim(f"  PID {pid} {SLOW_START_NOTICE} "
                      f"(waiting up to {START_SLOW_TIMEOUT:g}s)"))

        outcome = wait_out_start(pid, host, port, on_slow=on_slow)
        if outcome == "running":
            print(yellow(f"MoolMesh daemon already running (PID {pid})"))
            return 0
        if outcome == "exited":
            return None
        if outcome == "stuck":
            print(red(f"Error: MoolMesh daemon (PID {pid}) is alive but did not "
                      f"answer on port {port} within {START_SLOW_TIMEOUT:g}s"),
                  file=sys.stderr)
            print(dim(f"  Check again with: mool daemon status — or end it: kill {pid}"),
                  file=sys.stderr)
            return 1
        # "stopping": a stop arrived while we waited — wait it out below.
    print(dim(f"  Daemon PID {pid} is shutting down; "
              f"waiting for it to finish (up to {STOP_TIMEOUT:g}s)"))
    outcome = wait_out_shutdown(pid, host, port)
    if outcome == "exited":
        return None
    if outcome == "running":
        print(yellow(f"MoolMesh daemon already running (PID {pid})"))
        return 0
    _print_still_shutting_down(pid, STOP_TIMEOUT)
    return 1


# ── Run at login (#76) ───────────────────────────────────────────────

def _autostart_delegates(args: argparse.Namespace) -> bool:
    """Should start/stop/restart go through the supervisor? (#76, 1b)

    Yes when ``mool daemon install`` registered the daemon, unless this call
    is the supervised process itself (``--foreground`` or running under
    systemd): delegating there would recurse.
    """
    from hub import autostart
    from hub.daemon import _is_supervised
    if getattr(args, "foreground", False) or _is_supervised():
        return False
    return autostart.managed_state() is not None


# How long a supervised start/restart waits for /health before a new daemon
# PID that is alive turns it into a slow-start wait (#108).
SUPERVISED_START_TIMEOUT = 15.0


def _delegate_to_supervisor(args: argparse.Namespace) -> int:
    """Run start/stop/restart through the supervisor that owns the daemon.

    Chosen over "detect and warn": the supervisor stays the single owner of
    the process, so a manual start can never add a second daemon next to the
    supervised one, and the supervisor's state never drifts from reality.
    """
    from hub import autostart
    from hub.daemon import (
        read_pid, stop_daemon, wait_for_pid_exit, wait_until_serving,
        _fetch_health, _probe_host, DaemonStopTimeout, STOP_TIMEOUT,
        SLOW_START_NOTICE, START_SLOW_TIMEOUT, mark_stop_requested,
    )

    state = autostart.managed_state()
    action = args.daemon_command
    name = autostart.MECHANISM_NAMES[state.mechanism]
    host = state.host or "localhost"
    port = state.port or 5200

    if action == "start":
        code = _check_existing_for_start(host, port)
        if code is not None:
            return code
    # The PID the supervisor is about to stop: stop/restart wait for it to be
    # gone, since `launchctl kill` returns before the process exits (#96).
    old_pid = read_pid() if action in ("stop", "restart") else None
    if old_pid:
        # A start meanwhile must see a shutdown, not a slow start (#111).
        mark_stop_requested(old_pid)
    ignored = [f for f in ("host", "port", "project", "providers")
               if getattr(args, f, None) not in (None, "localhost")]
    if action != "stop" and ignored:
        print(yellow(f"  Autostart is installed: --{', --'.join(ignored)} ignored; "
                     f"the registered command is used ({state.path})."))
        print(dim("  To change it: mool daemon install --host H --port P"))

    commands = autostart.supervisor_commands(action, state.mechanism)
    if action in ("stop", "restart") and state.mechanism == "schtasks":
        # Task Scheduler never revives a stopped process: stop it directly.
        try:
            stop_daemon()
        except DaemonStopTimeout as exc:
            _print_still_shutting_down(exc.pid, exc.timeout)
            return 1
    for cmd in commands or []:
        result = autostart._run(cmd)
        if result.returncode != 0:
            print(red(f"Error: {autostart.display(cmd)} failed "
                      f"(exit {result.returncode})"), file=sys.stderr)
            detail = (result.stderr or result.stdout or "").strip()
            if detail:
                print(dim(f"  {detail}"), file=sys.stderr)
            print(dim("  The autostart registration may be out of date: "
                      "mool daemon install"), file=sys.stderr)
            return 1

    if old_pid and not wait_for_pid_exit(old_pid, STOP_TIMEOUT):
        _print_still_shutting_down(old_pid, STOP_TIMEOUT)
        return 1

    if action == "stop":
        print(green(f"MoolMesh daemon stopped via {name}"))
        print(dim("  It starts again at the next login, or with: mool daemon start"))
        return 0

    # Wait for the new daemon's /health. Past SUPERVISED_START_TIMEOUT a new
    # PID that is alive is a slow start (a migration backing up events.db):
    # keep waiting up to START_SLOW_TIMEOUT instead of a false error (#108).
    probe = _probe_host(host)
    found: dict = {}
    seen: list[int] = []

    def ready() -> bool:
        health = _fetch_health(probe, port)
        if (health and health.get("status") in ("healthy", "degraded")
                and (old_pid is None or health.get("pid") != old_pid)):
            found["health"] = health
            return True
        return False

    def alive() -> bool | None:
        # The supervised daemon writes the pidfile before opening the DBs.
        pid = read_pid()   # None when absent or no longer alive
        if pid and pid != old_pid:
            if pid not in seen:
                seen.append(pid)
            return True
        return False if seen else None

    def on_slow() -> None:
        print(dim(f"  PID {seen[-1]} {SLOW_START_NOTICE} "
                  f"(waiting up to {START_SLOW_TIMEOUT:g}s)"))

    outcome = wait_until_serving(ready, alive, timeout=SUPERVISED_START_TIMEOUT,
                                 on_slow=on_slow)
    verb = "restarted" if action == "restart" else "started"
    if outcome == "ready":
        health = found["health"]
        print(green(f"MoolMesh daemon {verb} via {name} (PID {health.get('pid')})"))
        print(f"  Dashboard → http://{host}:{port}")
        return 0
    if outcome == "exited":
        print(red(f"Error: {name} {verb} the daemon but it (PID {seen[-1]}) exited "
                  f"before answering on port {port}"), file=sys.stderr)
    else:
        waited = START_SLOW_TIMEOUT if seen else SUPERVISED_START_TIMEOUT
        print(red(f"Error: {name} {verb} the daemon but nothing answered on port "
                  f"{port} within {waited:g}s"), file=sys.stderr)
    if state.mechanism == "systemd":
        print(dim(f"  Logs → journalctl --user -u {autostart.SYSTEMD_UNIT}"), file=sys.stderr)
    else:
        from hub.daemon import LOG_FILE
        print(dim(f"  Logs → {LOG_FILE}"), file=sys.stderr)
    return 1


def _dev_interpreter_warning() -> str | None:
    """Warn when the interpreter is a development venv, not pipx/uv tool."""
    method = _detect_install_method()
    if method == "venv":
        return (f"{sys.executable} is a development virtualenv (not pipx / uv "
                "tool): the autostart breaks if that venv is moved or deleted.")
    return None


def cmd_daemon_install(args: argparse.Namespace) -> int:
    """``mool daemon install`` — register the daemon to start at login (#76).

    Exit codes: 0 installed (or dry run); 1 a hand-written file is in the way
    (rerun with --force), or a supervisor command failed; 2 unsupported OS.
    """
    from hub import autostart
    from hub.daemon import read_pid, stop_daemon, _pid_is_supervised, DaemonStopTimeout

    mechanism = autostart.detect_mechanism()
    if mechanism is None:
        print(red(f"Error: no supported autostart mechanism on {sys.platform}"),
              file=sys.stderr)
        return 2
    dry = args.dry_run
    plan = autostart.build_install_plan(mechanism, args.host, args.port)
    name = autostart.MECHANISM_NAMES[mechanism]
    print(bold(f"MoolMesh autostart — {name}"))
    print(f"  File: {plan.path}")

    warning = _dev_interpreter_warning()
    if warning:
        print(yellow(f"  Warning: {warning}"))
    for note in plan.notes:
        print(yellow(f"  Warning: {note}"))

    # A registration not created by `install` is never overwritten silently.
    current = autostart.inspect(mechanism)
    foreign_text: str | None = None
    if mechanism == "schtasks":
        if not current.exists and not dry and autostart.windows_task_exists():
            foreign_text = autostart.windows_task_xml()
    elif current.exists and not current.managed:
        try:
            foreign_text = current.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            foreign_text = ""
    if foreign_text is not None:
        what = (f"a Task Scheduler task named {autostart.WINDOWS_TASK}"
                if mechanism == "schtasks" else str(current.path))
        if not args.force:
            print(red(f"Error: {what} already exists and was not created by "
                      "`mool daemon install`."), file=sys.stderr)
            if mechanism != "schtasks":
                diff = autostart.unified_diff(foreign_text, plan.content, current.path)
                if diff:
                    print(diff, file=sys.stderr)
            print(dim("  Rerun with --force to replace it (a backup copy is "
                      "saved first)."), file=sys.stderr)
            return 1

    if dry:
        print(dim("  Dry run — nothing is written or executed."))
        print()
        print(plan.content.rstrip("\n"))
        print()
        if foreign_text is not None:
            print(dim(f"  Would back up the existing file to "
                      f"{autostart.backup_path(current.path, mechanism)}"))
        pid = read_pid()
        if pid and not _pid_is_supervised(pid):
            print(dim(f"  Would stop the running daemon (PID {pid}) first."))
        print("  Commands:")
        for cmd in plan.activate:
            print(f"    {autostart.display(cmd)}")
        if plan.fallback:
            print(dim("  If those fail: "
                      + " ; ".join(autostart.display(c) for c in plan.fallback)))
        if mechanism == "systemd":
            print(dim('  Then checks linger: loginctl show-user "$USER" -p Linger'))
        return 0

    if foreign_text is not None:
        if mechanism == "schtasks":
            backup = autostart.backup_path(
                Path.home() / ".moolmesh" / f"{autostart.WINDOWS_TASK}-task.xml",
                mechanism)
        else:
            backup = autostart.backup_path(current.path, mechanism)
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(foreign_text, encoding="utf-8")
        print(yellow(f"  Backed up the existing registration → {backup}"))

    # A daemon started by hand would hold the port and make the supervised
    # one fail its bind: stop it so exactly one daemon remains.
    pid = read_pid()
    if pid and not _pid_is_supervised(pid):
        print(dim(f"  Stopping the running daemon (PID {pid}) so the supervisor owns it"))
        try:
            stop_daemon()
        except DaemonStopTimeout as exc:
            _print_still_shutting_down(exc.pid, exc.timeout)
            return 1

    plan.path.parent.mkdir(parents=True, exist_ok=True)
    plan.path.write_text(plan.content, encoding="utf-8")
    print(green(f"  ✓ Wrote {plan.path}"))

    if not _run_activation(plan.activate, plan.fallback, mechanism):
        return 1

    if mechanism == "systemd":
        _report_linger()
    print(green(f"MoolMesh autostart installed ({name})"))
    print(dim(f"  Command: {autostart.display(plan.argv)}"))
    print(dim("  Remove with: mool daemon uninstall"))
    return 0


def _run_activation(commands: list, fallback: list, mechanism: str) -> bool:
    """Run activation commands; launchd falls back to load/unload -w."""
    from hub import autostart
    for i, cmd in enumerate(commands):
        result = autostart._run(cmd)
        if result.returncode == 0:
            print(dim(f"  ✓ {autostart.display(cmd)}"))
            continue
        # launchd: `bootout` of a job that is not loaded fails — expected.
        if mechanism == "launchd" and cmd[1] == "bootout":
            continue
        if fallback:
            print(yellow(f"  {autostart.display(cmd)} failed (exit "
                         f"{result.returncode}); trying the legacy commands"))
            ok = True
            for fb in fallback:
                r = autostart._run(fb)
                legacy_unload = fb[1] == "unload"
                if r.returncode != 0 and not legacy_unload:
                    ok = False
                    print(red(f"Error: {autostart.display(fb)} failed: "
                              f"{(r.stderr or r.stdout or '').strip()}"), file=sys.stderr)
            return ok
        print(red(f"Error: {autostart.display(cmd)} failed (exit "
                  f"{result.returncode})"), file=sys.stderr)
        detail = (result.stderr or result.stdout or "").strip()
        if detail:
            print(dim(f"  {detail}"), file=sys.stderr)
        return False
    return True


def _report_linger() -> None:
    from hub import autostart
    linger = autostart.linger_enabled()
    if linger is True:
        print(green("  ✓ Linger is enabled: the daemon starts at boot, before any login"))
    elif linger is False:
        print(yellow("  Warning: linger is off — after a reboot the daemon only "
                     "starts once you log in."))
        print(yellow('  To start it at boot: loginctl enable-linger "$USER"'))
    else:
        print(dim('  Could not read linger (loginctl show-user "$USER" -p Linger)'))


def cmd_daemon_uninstall(args: argparse.Namespace) -> int:
    """``mool daemon uninstall`` — remove only what ``install`` created (#76)."""
    from hub import autostart

    mechanism = autostart.detect_mechanism()
    if mechanism is None:
        print(red(f"Error: no supported autostart mechanism on {sys.platform}"),
              file=sys.stderr)
        return 2
    state = autostart.inspect(mechanism)
    if not state.exists:
        print(yellow("MoolMesh autostart is not installed — nothing to remove"))
        return 0
    if not state.managed:
        print(red(f"Error: {state.path} was not created by `mool daemon install`; "
                  "leaving it untouched."), file=sys.stderr)
        return 1

    commands, fallback = autostart.uninstall_commands(mechanism, state.path)
    if args.dry_run:
        print(dim("Dry run — nothing is removed or executed."))
        if mechanism == "schtasks":
            print("  Would stop the running daemon (mool daemon stop)")
        for cmd in commands:
            print(f"  {autostart.display(cmd)}")
        if fallback:
            print(dim("  If that fails: "
                      + " ; ".join(autostart.display(c) for c in fallback)))
        print(f"  Would remove {state.path}")
        return 0

    if mechanism == "schtasks":
        from hub.daemon import stop_daemon, DaemonStopTimeout
        try:
            stop_daemon()
        except DaemonStopTimeout as exc:
            # Removing the registration still proceeds; only the process lingers.
            _print_still_shutting_down(exc.pid, exc.timeout)
    ok = True
    for cmd in commands:
        result = autostart._run(cmd)
        if result.returncode == 0:
            print(dim(f"  ✓ {autostart.display(cmd)}"))
            continue
        if fallback:
            for fb in fallback:
                if autostart._run(fb).returncode != 0:
                    ok = False
            continue
        ok = False
        print(yellow(f"  {autostart.display(cmd)} failed (exit {result.returncode}): "
                     f"{(result.stderr or result.stdout or '').strip()}"))
    state.path.unlink(missing_ok=True)
    if mechanism == "systemd":
        autostart._run(["systemctl", "--user", "daemon-reload"])
    print(green(f"  ✓ Removed {state.path}"))
    if ok:
        print(green("MoolMesh autostart uninstalled"))
        return 0
    print(yellow("MoolMesh autostart file removed, but the supervisor reported "
                 "an error (see above)"))
    return 1


def _print_daemon_status() -> int:
    """Print daemon + per-watcher status.

    Returns the CLI exit code: 0 when the daemon is not running, running and
    healthy, or when /health is unreachable; 1 when the daemon reports
    ``degraded`` (a watcher thread died or stalled, issue #65) so scripts can
    react.
    """
    import json
    from urllib.request import urlopen
    from hub.daemon import daemon_status

    info = daemon_status()
    if info is None:
        print(yellow("MoolMesh daemon is not running"))
        _print_autostart_status()
        return 0

    uptime = info["uptime_seconds"]
    if uptime >= 3600:
        uptime_str = f"{uptime // 3600}h {(uptime % 3600) // 60}m"
    elif uptime >= 60:
        uptime_str = f"{uptime // 60}m {uptime % 60}s"
    else:
        uptime_str = f"{uptime}s"

    print(green("MoolMesh daemon is running"))
    print(f"  PID:    {info['pid']}")
    print(f"  Uptime: {uptime_str}")

    code = 0
    # Query the running daemon for live stats + watcher health (#65)
    try:
        host, port = _daemon_endpoint(info["pid"])
        with urlopen(f"http://{host}:{port}/health", timeout=2) as resp:
            health = json.loads(resp.read())
        print(f"  Port:   {port}")
        health_pid = health.get("pid")
        if health_pid is not None and health_pid != info["pid"]:
            print(yellow(f"  Health: port {port} answers for PID {health_pid}, "
                         f"not pidfile PID {info['pid']}"))
        else:
            print(f"  Events: {health.get('events_count', 0):,}")
            status = health.get("status", "healthy")
            if status == "degraded":
                print(f"  Status: {red('degraded')} (a watcher is dead or stalled)")
                code = 1
            else:
                print(f"  Status: {green('healthy')}")
            _print_watcher_status(health.get("watchers") or {})
    except Exception:
        pass

    # Show monitored repos (masked under hide_project_names, like every other
    # human surface — the names must not leak through daemon status).
    try:
        from hub.config import load_config, masked_label
        config = load_config()
        if config.repos:
            labels = [
                masked_label(f"{r.owner}/{r.repo}", config.hide_project_names)
                for r in config.repos
            ]
            print(f"  Repos:  {', '.join(labels)}")
    except Exception:
        pass

    log_kb = info.get("log_size", 0) / 1024
    if log_kb > 1024:
        print(dim(f"  Log:    {log_kb / 1024:.1f} MB"))
    else:
        print(dim(f"  Log:    {log_kb:.0f} KB"))
    _print_autostart_status()
    return code


def _status_port(pid: int | None = None) -> int:
    """The port to probe: the daemon's endpoint file, else autostart, else 5200."""
    from hub import autostart, daemon
    if pid is not None:
        endpoint = daemon.read_endpoint(pid)
        if endpoint is not None:
            return int(endpoint["port"])
    try:
        state = autostart.managed_state()
    except OSError:
        state = None
    return (state.port if state is not None else None) or 5200


def _daemon_endpoint(pid: int) -> tuple[str, int]:
    """(probe host, port) of the running daemon: endpoint file, else fallback."""
    from hub import daemon
    endpoint = daemon.read_endpoint(pid)
    if endpoint is not None:
        return daemon._probe_host(endpoint["host"]), int(endpoint["port"])
    return "localhost", _status_port()


def _autostart_summary() -> dict | None:
    """Autostart registration as a dict (``None`` on an unsupported OS)."""
    from hub import autostart
    try:
        state = autostart.inspect()
    except OSError:
        return None
    return state.as_dict() if state is not None else None


def _print_autostart_status() -> None:
    """One status line: is the daemon registered to start at login? (#76)"""
    from hub import autostart
    summary = _autostart_summary()
    if summary is None:
        return
    name = autostart.MECHANISM_NAMES[summary["mechanism"]]
    if not summary["installed"]:
        print(dim("  Autostart: not installed (mool daemon install)"))
    elif summary["managed"]:
        print(f"  Autostart: {green('installed')} ({name}) → {summary['path']}")
        if summary["python_exists"] is False:
            print(red(f"    interpreter missing: {summary['python']} — "
                      "rerun mool daemon install"))
    else:
        print(f"  Autostart: {yellow('hand-written')} ({name}) → {summary['path']}")


def _print_watcher_status(watchers: dict) -> None:
    """One line per provider watcher: liveness, last cycle, error, quarantine."""
    if not watchers:
        return
    print("  Watchers:")
    for provider in sorted(watchers):
        w = watchers[provider] or {}
        if not w.get("alive", True) or w.get("stalled"):
            state = red("DEAD" if not w.get("alive", True) else "STALLED")
        else:
            state = green("alive")
        last = _humanize_age(w.get("last_cycle_at"))
        extra = ""
        err = w.get("last_error")
        if err:
            file_part = f" ({err.get('file')})" if err.get("file") else ""
            extra += f"  {yellow('error:')} {err.get('type', '?')}{file_part}"
        quarantined = w.get("quarantined_files", 0)
        if quarantined:
            extra += f"  {yellow(f'quarantined: {quarantined}')}"
        print(f"    {provider:10} {state:14} last cycle: {last}{extra}")


def _humanize_age(iso: str | None) -> str:
    """``"12s ago"`` from an ISO timestamp; ``"never"`` when absent."""
    if not iso:
        return "never"
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return "?"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    seconds = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
    if seconds >= 3600:
        return f"{seconds // 3600}h ago"
    if seconds >= 60:
        return f"{seconds // 60}m ago"
    return f"{seconds}s ago"


def cmd_status(args: argparse.Namespace) -> None:
    if getattr(args, "json_output", False):
        code = _print_daemon_status_json()
    else:
        code = _print_daemon_status()
    if code:
        raise SystemExit(code)


def _print_daemon_status_json() -> int:
    """JSON variant of ``_print_daemon_status``; same exit-code contract."""
    import json as _json
    from urllib.request import urlopen
    from hub.daemon import daemon_status

    info = daemon_status()
    if info is None:
        print(_json.dumps({"running": False, "autostart": _autostart_summary()}))
        return 0

    result = {"running": True, "pid": info["pid"], "uptime_seconds": info["uptime_seconds"],
              "autostart": _autostart_summary()}

    code = 0
    try:
        host, port = _daemon_endpoint(info["pid"])
        with urlopen(f"http://{host}:{port}/health", timeout=2) as resp:
            health = _json.loads(resp.read())
        result["port"] = port
        health_pid = health.get("pid")
        if health_pid is not None and health_pid != info["pid"]:
            result["pid_match"] = False
            result["health_pid"] = health_pid
        else:
            result["events_count"] = health.get("events_count", 0)
            result["version"] = health.get("version")
            result["status"] = health.get("status", "healthy")
            result["watchers"] = health.get("watchers") or {}
            if result["status"] == "degraded":
                code = 1
    except Exception:
        pass

    try:
        from hub.config import load_config, masked_label
        config = load_config()
        if config.repos:
            result["repos"] = [
                masked_label(f"{r.owner}/{r.repo}", config.hide_project_names)
                for r in config.repos
            ]
    except Exception:
        pass

    print(_json.dumps(result))
    return code


_TMUX_DOTS = {"rojo": "🔴", "ambar": "🟡", "verde": "🟢", "gris": "⚪"}


def _tmux_age(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _tmux_status_needs_sweep(db_path: Path) -> bool:
    from hub.tmux.store import TmuxStore
    if not db_path.exists():
        return True
    store = TmuxStore(db_path)
    try:
        hosts, views = store.load_views()
    finally:
        store.close()
    return not hosts and not views


def cmd_tmux_status(args: argparse.Namespace) -> None:
    """``mool tmux status``: last snapshot, or a one-shot local sweep."""
    import json as _json
    import socket
    import time

    from hub.config import load_config
    from hub.tmux.model import (HostStatus, PaneView, api_document)
    from hub.tmux.store import TmuxStore, default_db_path

    config = load_config()
    db_path = default_db_path()
    now = time.time()
    hosts: list[HostStatus]
    views: list[PaneView]
    summaries = {}
    muted: set[str] = set(getattr(config, "tmux_muted", []) or [])
    if _tmux_status_needs_sweep(db_path):
        from hub.tmux.agents import load_claude_sessions
        from hub.tmux.attention import AttentionTracker, Params
        from hub.tmux.collector import collect_local
        from hub.tmux.signals import SignalTracker
        from hub.tmux.service import view_privacy_terms

        status, panes = collect_local(socket.gethostname())
        agents = load_claude_sessions(Path.home() / ".claude" / "sessions")
        denial_terms, _shared = view_privacy_terms(config)
        tracker = SignalTracker(
            hide_project_names=config.hide_project_names,
            denylist=denial_terms,
            privacy_match=getattr(config, "tmux_privacy_match", "substring"))
        signals = tracker.update(panes, agents)
        attention_tracker = AttentionTracker(
            Params.for_sweep(config.tmux_local_interval))
        items = [(raw, signals[raw.key]) for raw in panes if raw.key in signals]
        attention = attention_tracker.update(items, now, {})
        hosts = [status]
        views = [PaneView(raw=raw, signals=signals[raw.key],
                          attention=attention.get(raw.key))
                 for raw in panes if raw.key in signals]
    else:
        store = TmuxStore(db_path)
        try:
            hosts, views = store.load_views()
            summaries = store.load_summaries()
            muted |= set(store.load_muted())
        finally:
            store.close()

    doc = api_document(
        hosts, views, summaries, {}, now,
        agent_url=config.tmux_dashboard_url,
        hide_project_names=config.hide_project_names,
        muted=muted)
    if getattr(args, "json_output", False):
        print(_json.dumps(doc, indent=1, ensure_ascii=False))
        return

    for hs in doc["hosts"]:
        if hs["status"] != "ok":
            line = f"{hs['host']}: {hs['status']}"
            if hs.get("error"):
                line += f" {hs['error']}"
            print(line)
    for hs in doc["hosts"]:
        for session in hs["sessions"]:
            for window in session["windows"]:
                label = window.get("label") or window.get("name") or ""
                print(
                    f"ventana {hs['host']} {session['name']}:{window['index']} · "
                    f"{label}  actividad: {window['activity']}  "
                    f"🔴 {window['needs']} 🟡 {window['review']}")
                for pane in window["panes"]:
                    light = pane["light"]
                    text = pane["phrase"] or ", ".join(pane["reasons"])
                    age = pane["changed_ago_s"]
                    age_val = int(age) if age is not None else None
                    print(
                        f"{_TMUX_DOTS.get(light, '⚪')} {light:<5} "
                        f"{pane['state']:<7} {pane['activity']:<10} "
                        f"{pane['attention']:<13} "
                        f"{hs['host']} {session['name']}:{window['index']}."
                        f"{pane['index']} {pane['command']} "
                        f"[{pane['project']}] — {text} ({_tmux_age(age_val)})")
    counts = doc["counts"]
    print(
        f"te_necesita: {counts['te_necesita']}  "
        f"para_revisar: {counts['para_revisar']}  "
        f"trabajando: {counts['trabajando']}  "
        f"quietos: {counts['quietos']}")


def _tmux_privacy_paths(db_path: Path) -> list[str]:
    """Paths of the stored snapshot, or of a one-shot local sweep if empty."""
    import socket

    if db_path.exists():
        from hub.tmux.store import TmuxStore
        store = TmuxStore(db_path)
        try:
            _hosts, views = store.load_views()
        finally:
            store.close()
        if views:
            return [view.raw.path or "" for view in views]
    from hub.tmux.collector import collect_local
    _status, panes = collect_local(socket.gethostname())
    return [raw.path or "" for raw in panes]


def cmd_tmux_privacy_check(args: argparse.Namespace) -> None:
    """``mool tmux privacy-check``: per-term counts, never paths or names."""
    import json as _json

    from hub.config import load_config
    from hub.tmux.signals import privacy_report
    from hub.tmux.service import view_privacy_terms
    from hub.tmux.store import default_db_path

    config = load_config()
    terms, _shared = view_privacy_terms(config)
    privacy = str(getattr(config, "tmux_privacy", "shared")
                  or "shared").strip().lower()
    match = getattr(config, "tmux_privacy_match", "substring")
    report = privacy_report(
        _tmux_privacy_paths(default_db_path()), terms, match)
    payload = {"privacy": privacy, **report}
    if getattr(args, "json_output", False):
        print(_json.dumps(payload, indent=1, ensure_ascii=False))
        return
    print(f"modo de privacidad: {payload['privacy']}")
    print(f"modo de coincidencia: {payload['match']}")
    print(f"panes: {payload['panes']} · privados: {payload['private']}")
    if payload["terms"]:
        print("por término:")
        for item in payload["terms"]:
            print(f"  {item['term']}: {item['panes']}")
    else:
        print("sin términos de privacidad")


def cmd_tmux_serve(args: argparse.Namespace) -> None:
    """``mool tmux serve``: tmux-only HTTP view of the observer."""
    from hub.config import load_config
    from hub.tmux.http import serve
    serve(args.host, args.port, load_config())


def cmd_tmux_demo(args: argparse.Namespace) -> None:
    """``mool tmux demo``: disposable fake tmux session, or ``--stop``."""
    import shutil

    from hub.tmux.demo import (DEMO_SESSION, DemoError, create_demo,
                               demo_instructions, stop_demo)

    if shutil.which("tmux") is None:
        print("tmux no está instalado; instalalo para usar `mool tmux demo`.",
              file=sys.stderr)
        raise SystemExit(1)
    try:
        if getattr(args, "stop", False):
            if stop_demo():
                print(f"Demo detenida: sesión tmux '{DEMO_SESSION}' borrada.")
            else:
                print(f"No se pudo detener la demo: no hay sesión "
                      f"'{DEMO_SESSION}' en marcha.", file=sys.stderr)
                raise SystemExit(1)
            return
        create_demo()
    except DemoError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    print(demo_instructions())


def cmd_report(args: argparse.Namespace) -> None:
    from datetime import date
    from pathlib import Path
    from hub.batch_reporter import generate_report

    if args.mode == "auto":
        if args.output:
            base = Path(args.output)
        else:
            base = Path.home() / ".moolmesh" / "reports"
        output_dir = base / date.today().isoformat()
        output_dir.mkdir(parents=True, exist_ok=True)
        print(f"Auto report → {output_dir}")
    else:
        output_dir = Path(args.output) if args.output else None

    generate_report(
        project_filter=args.project,
        provider_filter=args.provider,
        output_dir=output_dir,
        complete=getattr(args, "complete", False),
    )


def cmd_discover(args: argparse.Namespace) -> None:
    discovery = ProjectDiscovery()

    if args.provider:
        provider_map = {
            "claude": discovery.discover_claude,
            "codex": discovery.discover_codex,
            "qwen": discovery.discover_qwen,
            "opencode": discovery.discover_opencode,
            "cursor": discovery.discover_cursor,
            "pi": discovery.discover_pi,
            "antigravity": discovery.discover_antigravity,
        }
        projects = provider_map[args.provider]()
    else:
        projects = discovery.discover_all()

    if getattr(args, "json_output", False):
        import json as _json
        result = [
            {
                "provider": p.provider.value,
                "name": p.name,
                "path": str(p.path),
                "session_files": len(p.session_files),
            }
            for p in projects
        ]
        print(_json.dumps(result))
        return

    if not projects:
        print(yellow("No projects found."))
        return

    by_provider: dict[str, list] = {}
    for p in projects:
        by_provider.setdefault(p.provider.value, []).append(p)

    for provider, projs in sorted(by_provider.items()):
        total_files = sum(len(p.session_files) for p in projs)
        print(f"\n  {bold(f'[{provider.upper()}]')} {len(projs)} projects, {total_files} session files")
        print(f"  {'─' * 50}")
        for p in projs:
            print(f"    {p.name:<30} {len(p.session_files):>4} files  {dim(str(p.path))}")

    total_projects = len(projects)
    total_files = sum(len(p.session_files) for p in projects)
    print(f"\n  Total: {total_projects} projects, {total_files} session files\n")


def _parse_since(value: str | None) -> float | None:
    """``--since YYYY-MM-DD`` → epoch seconds at local midnight (None = all)."""
    if not value:
        return None
    from datetime import datetime
    try:
        return datetime.strptime(value, "%Y-%m-%d").timestamp()
    except ValueError:
        print(red(f"  --since inválido: {value!r} (formato YYYY-MM-DD)"))
        sys.exit(2)


def cmd_digest_backfill(args: argparse.Namespace) -> int:
    """Backfill missing L3 digests using the configured local Qwen provider."""
    from hub.cache.git_store import GitStore
    from hub.config import load_config
    from hub.digests.backfill import BackfillError, run_backfill
    from hub.integrations import LocalLLMClient, build_llm_client

    config = load_config()
    if getattr(config, "llm_provider", "") != "qwen_local":
        print(red("Error: mool digest backfill requiere [llm] provider = "
                  "\"qwen_local\" (servidores locales de la tailnet o de "
                  "la máquina)."), file=sys.stderr)
        return 2
    try:
        client = build_llm_client(config)
    except ValueError as exc:
        print(red(f"Error: {exc}"), file=sys.stderr)
        return 2
    if not isinstance(client, LocalLLMClient):
        print(red("Error: no se pudo construir el proveedor local qwen_local."),
              file=sys.stderr)
        return 2
    max_concurrent = getattr(args, "max_concurrent", 1)
    store = GitStore()
    try:
        report = run_backfill(
            store, client,
            since=getattr(args, "since", ""),
            period=getattr(args, "period", "daily"),
            repo_filter=getattr(args, "repo", None),
            dry_run=bool(getattr(args, "dry_run", False)),
            hide_project_names=bool(getattr(config, "hide_project_names", False)),
            max_concurrent=max_concurrent,
        )
    except BackfillError as exc:
        print(red(f"Error: {exc}"), file=sys.stderr)
        return 2
    finally:
        store.close()
    return 1 if report.get("failed") else 0


def cmd_digest_export(args: argparse.Namespace) -> int:
    """Export already-saved digests to Markdown + JSON. Never calls an LLM."""
    from hub.cache.git_store import GitStore
    from hub.config import load_config
    from hub.digests.export import ExportError, run_export

    config = load_config()
    try:
        run_export(
            GitStore.DEFAULT_DB_PATH,
            since=args.since,
            until=getattr(args, "until", None),
            period=getattr(args, "period", "daily"),
            repo_filter=getattr(args, "repo", None),
            out_dir=args.dir,
            min_level=getattr(args, "min_level", 3),
            hide_project_names=bool(
                getattr(config, "hide_project_names", False)),
        )
    except ExportError as exc:
        print(red(f"Error: {exc}"), file=sys.stderr)
        return 2
    return 0


def _print_backfill_report(report, verbose: bool) -> None:
    from hub.config import load_config, masked_label
    hide = load_config().hide_project_names
    title = "Backfill (simulación, no escribe)" if report.dry_run else "Backfill"
    print(f"\n  {bold(title)} — {report.elapsed:.1f}s")
    print(f"  {'─' * 66}")
    tot_ev = tot_new = 0
    for r in report.providers:
        skipped = r.skipped_cloud + r.skipped_error + r.skipped_empty
        print(f"  {bold(r.provider.upper())}")
        print(f"    archivos vistos:        {r.seen:>7,}")
        verb = "a procesar" if report.dry_run else "procesados"
        print(f"    {verb + ':':<24}{r.processed:>7,}   "
              f"({r.pending_bytes / 1_048_576:,.1f} MB nuevos)")
        print(f"    ya al día:              {r.up_to_date:>7,}")
        print(f"    en ventana del daemon:  {r.in_window:>7,}   (los lee el daemon en vivo)")
        print(f"    salteados:              {skipped:>7,}   "
              f"(nube {r.skipped_cloud}, error {r.skipped_error}, vacíos {r.skipped_empty})")
        if r.cloud_dirs:
            print(yellow(f"    directorios en la nube sin listar: {r.cloud_dirs}"))
        if r.fingerprint_collisions:
            print(yellow(f"    archivos con huella repetida (1er KB igual): "
                         f"{r.fingerprint_collisions}"))
        if r.collision_files:
            if report.dry_run:
                print(yellow(f"    a recuperar por colisión: {r.collision_files} archivos "
                             f"(se releen desde el inicio)"))
            else:
                print(yellow(f"    recuperados por colisión: {r.collision_recovered:,} eventos "
                             f"({r.collision_files} archivos releídos)"))
        if not report.dry_run:
            print(f"    eventos insertados:     {r.events_inserted:>7,}   "
                  f"(de {r.events_parsed:,} leídos; el resto ya existía)")
            print(f"    sesiones nuevas:        {r.new_sessions:>7,}   "
                  f"({r.sessions_before:,} → {r.sessions_after:,})")
            print(dim(f"    transacción más larga:  {r.max_txn_seconds * 1000:.0f} ms"))
            tot_ev += r.events_inserted
            tot_new += r.new_sessions
        if r.limit_reached:
            print(yellow("    --limit alcanzado: volvé a correr para continuar"))
        if verbose:
            for path in r.processed_paths:
                shown = Path(path).name if hide else path
                print(dim(f"      + {shown}"))
            for reason, path in r.skipped_paths:
                shown = masked_label(path, True) if hide else path
                print(dim(f"      - [{reason}] {shown}"))
    print(f"  {'─' * 66}")
    if not report.dry_run:
        print(f"  Total: {tot_ev:,} eventos insertados, {tot_new:,} sesiones nuevas")
    print(dim(f"  Archivos modificados en las últimas {report.window_hours} h se dejan "
              "al daemon (sin choque con el proceso en vivo)."))
    if report.interrupted:
        print(yellow("  Interrumpido: lo ya guardado queda; volvé a correr para continuar."))
    print()


def cmd_backfill_reparse(args: argparse.Namespace) -> None:
    """``mool backfill --reparse codex|opencode``: re-ingest stored sessions (#45, #75)."""
    from hub.backfill import ReparseReport, run_reparse_codex, run_reparse_opencode
    from hub.cache.event_store import DEFAULT_DB_PATH, EventStore

    from hub.backfill import EventsDbUnreadable

    provider = args.reparse
    opencode = provider == "opencode"
    real = args.yes and not args.dry_run
    store = EventStore() if real else None
    report = ReparseReport()
    run = run_reparse_opencode if opencode else run_reparse_codex
    try:
        run(store, dry_run=not real, yes=args.yes, db_path=DEFAULT_DB_PATH, report=report)
    except EventsDbUnreadable as exc:
        print(red(f"  No se pudo abrir events.db en solo lectura: {exc}"))
        sys.exit(1)
    finally:
        if store is not None:
            store.close()

    name = "OpenCode" if opencode else "Codex"
    title = f"Re-parseo de {name}" + ("" if real else " (simulación, no escribe)")
    print(f"\n  {bold(title)} — {report.elapsed:.1f}s")
    print(f"  {'─' * 66}")
    if opencode:
        print(f"    sesiones en opencode.db:      {report.source_sessions:>7,}")
        print(f"    sesiones de OpenCode guardadas:{report.stored_sessions:>6,}")
        print(f"    a re-parsear:                 {report.sessions:>7,}   "
              f"({report.new_sessions:,} nuevas en events.db)")
    else:
        print(f"    sesiones de Codex guardadas:  {report.stored_sessions:>7,}")
        print(f"    a re-parsear:                 {report.sessions:>7,}   "
              f"({report.groups:,} grupos de rollouts)")
    print(f"    eventos a borrar:             {report.events_to_delete:>7,}")
    print(f"    eventos a insertar:           {report.events_to_insert:>7,}")
    if real:
        print(f"    eventos insertados:           {report.events_inserted:>7,}")
    print(f"    ya al día:                    {report.up_to_date:>7,}")
    if opencode:
        print(f"    ya no están en opencode.db:   {report.no_rollout:>7,}   (no se tocan)")
        print(f"    con actividad reciente:       {report.in_window:>7,}   "
              "(no se tocan; el daemon las está leyendo)")
    else:
        print(f"    sin rollout en disco:         {report.no_rollout:>7,}   (no se tocan)")
        print(f"    en ventana del daemon:        {report.in_window:>7,}   (no se tocan)")
    if report.unreadable:
        label = "sesiones ilegibles:" if opencode else "rollouts ilegibles:"
        print(yellow(f"    {label:<30}{report.unreadable:>7,}   (no se tocan)"))
    if report.skipped_cloud:
        print(yellow(f"    rollouts en la nube:          {report.skipped_cloud:>7,}   (no se tocan)"))
    if report.failed:
        unit = "sesiones" if opencode else "grupos"
        print(red(f"    {unit} revertidos por error:".ljust(34) + f"{report.failed:>7,}   (ver log)"))
    if report.backup_path:
        print(green(f"  Backup previo de events.db: {report.backup_path}"))
    if report.needs_yes or (opencode and not real and report.sessions):
        print(yellow(f"  Para ejecutarlo: mool backfill --reparse {provider} --yes "
                     "(se hace un backup de events.db antes de borrar)."))
    if report.interrupted:
        unit = "la sesión en curso se revirtió" if opencode else "el grupo en curso se revirtió"
        print(yellow(f"  Interrumpido: {unit}; volvé a correr."))
    print()
    if report.interrupted:
        sys.exit(130)


def cmd_backfill(args: argparse.Namespace) -> None:
    from hub.backfill import FILE_PROVIDERS, run_backfill
    from hub.cache.event_store import DEFAULT_DB_PATH, EventStore

    if getattr(args, "reparse", None):
        cmd_backfill_reparse(args)
        return

    providers = FILE_PROVIDERS if args.provider in (None, "all") else (args.provider,)
    since = _parse_since(args.since)
    store = None if args.dry_run else EventStore()
    print(f"  EventStore: {DEFAULT_DB_PATH}")

    def progress(rep) -> None:
        print(dim(f"  [{rep.provider}] {rep.processed:,} archivos, "
                  f"{rep.events_inserted:,} eventos…"), flush=True)

    from hub.backfill import BackfillReport, EventsDbUnreadable
    report = BackfillReport()
    try:
        run_backfill(
            store, providers=providers, since=since, dry_run=args.dry_run,
            limit=args.limit, db_path=DEFAULT_DB_PATH,
            progress=None if args.dry_run else progress, report=report,
        )
    except EventsDbUnreadable as exc:
        print(red(f"  No se pudo abrir events.db en solo lectura: {exc}"))
        sys.exit(1)
    finally:
        if store is not None:
            store.close()
    _print_backfill_report(report, args.verbose)
    if report.interrupted:
        sys.exit(130)


def cmd_doctor(args: argparse.Namespace) -> int:
    import shutil
    import socket
    import sys
    from pathlib import Path

    from hub import __version__

    print(f"\n  {bold('MoolMesh Doctor')} v{__version__}\n")

    checks_ok = 0
    checks_fail = 0

    # Python version
    v = sys.version_info
    if v >= (3, 11):
        print(green(f"  ✓ Python {v.major}.{v.minor}.{v.micro}"))
        checks_ok += 1
    else:
        print(red(f"  ✗ Python {v.major}.{v.minor}.{v.micro} (requires 3.11+)"))
        checks_fail += 1

    # Events DB
    config_dir = Path.home() / ".moolmesh"
    events_db = config_dir / "events.db"
    if events_db.exists():
        size_mb = events_db.stat().st_size / (1024 * 1024)
        try:
            from hub.cache.event_store import EventStore
            store = EventStore()
            count = store.count()
            store.close()
            print(green(f"  ✓ events.db ({size_mb:.1f} MB, {count:,} events)"))
        except Exception:
            print(yellow(f"  ~ events.db ({size_mb:.1f} MB, unreadable)"))
        checks_ok += 1
    else:
        print(dim("  - events.db (not created yet)"))

    # GitHub DB
    github_db = config_dir / "github.db"
    if github_db.exists():
        size_mb = github_db.stat().st_size / (1024 * 1024)
        try:
            from hub.cache.git_store import GitStore
            store = GitStore()
            repos = store.list_repos()
            total_commits = sum(store.count_commits(r["id"]) for r in repos)
            store.close()
            print(green(f"  ✓ github.db ({size_mb:.1f} MB, {total_commits:,} commits)"))
        except Exception:
            print(yellow(f"  ~ github.db ({size_mb:.1f} MB, unreadable)"))
        checks_ok += 1
    else:
        print(dim("  - github.db (not created yet)"))

    # Repos
    from hub.config import load_config
    config = load_config()
    for r in config.repos:
        repo_path = Path(r.path)
        if r.kind == "board":
            # Issues-only backlog (#93): no local clone to check.
            print(green(f"  ✓ Board: {r.owner}/{r.repo} (issues only, no git)"))
            checks_ok += 1
        elif r.kind == "remote":
            # Remote-only code repo (#94): followed through the API, no clone.
            print(green(f"  ✓ Remote: {r.owner}/{r.repo} (API only, no clone)"))
            checks_ok += 1
        elif repo_path.exists() and (repo_path / ".git").exists():
            print(green(f"  ✓ Repo: {r.owner}/{r.repo} (accessible)"))
            checks_ok += 1
        else:
            print(red(f"  ✗ Repo: {r.owner}/{r.repo} (not found: {r.path})"))
            checks_fail += 1

    # GitHub token(s) — names of owners only, never a value (E20 change 4)
    from hub.config import get_github_token, get_github_tokens
    token = get_github_token(config)
    owner_tokens = get_github_tokens(config)
    if token:
        source = "config" if config.github_token else "gh auth / env"
        print(green(f"  ✓ GitHub token: {source}"))
        checks_ok += 1
    if owner_tokens:
        owners = ", ".join(sorted(owner_tokens))
        print(green(f"  ✓ GitHub tokens by owner: {owners}"))
        if not token:
            checks_ok += 1
    elif not token:
        print(yellow("  ~ GitHub token: not available (optional)"))

    # Port of the running daemon (endpoint file, else autostart port / 5200)
    from hub.daemon import read_pid, _fetch_health
    daemon_pid = read_pid()
    if daemon_pid:
        probe_host, port = _daemon_endpoint(daemon_pid)
    else:
        probe_host, port = "localhost", _status_port()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("localhost", port))
        sock.close()
        print(green(f"  ✓ Port {port}: available"))
        checks_ok += 1
    except OSError:
        health = _fetch_health(probe_host, port) if daemon_pid else None
        health_pid = health.get("pid") if isinstance(health, dict) else None
        if daemon_pid and health is not None and (health_pid is None
                                                  or health_pid == daemon_pid):
            print(green(f"  ✓ Port {port}: in use by MoolMesh daemon (PID {daemon_pid})"))
            checks_ok += 1
        elif daemon_pid and health is not None and health_pid != daemon_pid:
            print(yellow(f"  ~ Port {port}: answers as MoolMesh PID {health_pid}, "
                         f"pidfile says {daemon_pid}"))
            checks_fail += 1
        else:
            print(yellow(f"  ~ Port {port}: in use by another process"))
            checks_fail += 1

    # Disk space
    usage = shutil.disk_usage(str(config_dir) if config_dir.exists() else str(Path.home()))
    free_gb = usage.free / (1024 ** 3)
    if free_gb > 1:
        print(green(f"  ✓ Disk: {free_gb:.0f} GB free"))
        checks_ok += 1
    else:
        print(red(f"  ✗ Disk: {free_gb:.1f} GB free (low)"))
        checks_fail += 1

    # Daemon status
    from hub.daemon import read_pid as _read_pid
    daemon_pid = _read_pid()
    autostart_info = _autostart_summary()
    autostart_managed = bool(autostart_info and autostart_info["installed"]
                             and autostart_info["managed"])
    if daemon_pid:
        print(green(f"  ✓ Daemon: running (PID {daemon_pid})"))
    elif autostart_managed:
        print(yellow("  ~ Daemon: not running — autostart is installed; "
                     "start it with: mool daemon start"))
    else:
        print(yellow("  ~ Daemon: not running — to start it at every login: "
                     "mool daemon install"))

    # Autostart (#76)
    failed = _doctor_autostart(autostart_info)
    checks_fail += failed
    checks_ok += 0 if failed else 1

    # Data freshness (#76)
    _doctor_freshness(daemon_pid is not None)

    # daemon.log size (#76)
    _doctor_log_size()

    # MCP servers — informational: old ones are a warning, never a failed check (#70)
    from hub.mcp_registry import run_dir
    _print_mcp_servers(run_dir(), __version__)

    print()
    if checks_fail == 0:
        print(green("  All checks passed.\n"))
        return 0
    print(yellow(f"  {checks_ok} passed, {checks_fail} failed\n"))
    return 1


def _doctor_autostart(info: dict | None) -> int:
    """Doctor's autostart line (#76). Returns 1 when it is a failed check."""
    from hub import autostart
    if info is None:
        print(dim(f"  - Autostart: not supported on {sys.platform}"))
        return 0
    name = autostart.MECHANISM_NAMES[info["mechanism"]]
    if not info["installed"]:
        print(dim("  - Autostart: not installed (mool daemon install)"))
        return 0
    label = "installed" if info["managed"] else "hand-written"
    if info["python_exists"] is False:
        print(red(f"  ✗ Autostart: {label} ({name}) → {info['path']} — its "
                  f"interpreter no longer exists: {info['python']}"))
        print(red("    Rerun: mool daemon install"
                  + (" --force" if not info["managed"] else "")))
        return 1
    print(green(f"  ✓ Autostart: {label} ({name}) → {info['path']}"))
    return 0


def _doctor_freshness(running: bool) -> None:
    """One freshness line: the three dates and the verdict (#76)."""
    from hub.cache.event_store import DEFAULT_DB_PATH as events_db
    from hub.cache.git_store import GitStore
    from hub.freshness import compute_freshness, format_age
    try:
        f = compute_freshness(events_db, GitStore.DEFAULT_DB_PATH, running=running)
    except Exception:  # noqa: BLE001 — diagnostics must keep going
        _log_cli("doctor: could not compute data freshness", exc_info=True)
        print(yellow("  ~ Data freshness: could not be computed"))
        return
    dates = (f"git sync {f['last_git_sync_at'] or 'never'}, "
             f"GitHub API sync {f['last_github_sync_at'] or 'never'}, "
             f"last ingest {f['last_ingest_at'] or 'never'}")
    if f["stale"]:
        why = ", ".join(f["stale_reasons"])
        extra = f"; {f['repos_stale']} repo(s) behind" if f["repos_stale"] else ""
        age = f["data_age_seconds"]
        newest = (f"newest data {format_age(age)} old" if age is not None
                  else "no synced data yet")
        print(yellow(f"  ~ Data freshness: STALE ({why}{extra}) — {newest}"))
    else:
        print(green(f"  ✓ Data freshness: current (threshold "
                    f"{f['stale_after_minutes']} min)"))
    print(dim(f"    {dates}"))


def _doctor_log_size() -> None:
    from hub.daemon import LOG_FILE, LOG_MAX_BYTES
    try:
        size = LOG_FILE.stat().st_size
    except OSError:
        return
    mb = size / (1024 * 1024)
    limit = LOG_MAX_BYTES / (1024 * 1024)
    if size > LOG_MAX_BYTES:
        print(yellow(f"  ~ daemon.log: {mb:.1f} MB (over {limit:.0f} MB — a running "
                     "daemon rotates it to daemon.log.1 within 10 min, or at "
                     "its next start)"))
    else:
        print(dim(f"  - daemon.log: {mb:.1f} MB"))


def _print_mcp_servers(directory, installed_version: str) -> None:
    """Doctor's "MCP servers" section (#70): live servers, flagging old code.

    Reads ``~/.moolmesh/run/mcp-<pid>.json``, deletes the files of servers that
    exited, and lists the live ones. It only reports — those processes belong to
    the user's agent sessions, so nothing is signalled or killed — and it does
    not count as a failed check.
    """
    from hub.mcp_registry import format_age, scan_run_dir

    none_msg = ("  - MCP servers: none registered "
                "(servers older than 1.26.2 don't register)")
    scan = scan_run_dir(directory, installed_version)
    if scan is None or (not scan.servers and not scan.removed and not scan.skipped):
        print(dim(none_msg))
        return

    if scan.servers:
        print(f"  {bold('MCP servers')}")
    for srv in scan.servers:
        line = (f"    PID {srv.pid}  v{srv.version or '?'}  "
                f"up {format_age(srv.started_at)}  parent {srv.ppid or '?'}")
        if srv.stale:
            print(yellow(f"{line}  stale — running old code"))
        else:
            print(dim(line))
    if scan.servers:
        n, m = len(scan.servers), scan.stale
        summary = f"{n} MCP server{'s' if n != 1 else ''}, {m} running old code"
        if m:
            print(yellow(f"  ~ {summary} — restart those agent sessions"))
        else:
            print(green(f"  ✓ {summary}"))
    else:
        print(dim(none_msg))
    if scan.removed:
        print(dim(f"    removed {scan.removed} run file(s) of servers that exited"))
    for name in scan.skipped:
        print(dim(f"    skipped unreadable run file: {name}"))


MCP_SPEC = "mcp>=1.2.0,<2"  # same bound as hub/mcp_server.py's PEP 723 header (#33)


def _has_uv_receipt(prefix: str) -> bool:
    """``uv tool`` writes ``uv-receipt.toml`` at the root of each tool's venv."""
    return Path(prefix, "uv-receipt.toml").is_file()


def _uv_tool_dir() -> str | None:
    """``uv tool dir`` output, or None when uv is missing or unusable."""
    import shutil
    import subprocess
    uv = shutil.which("uv")
    if not uv:
        return None
    try:
        result = subprocess.run([uv, "tool", "dir"], capture_output=True,
                                text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    out = result.stdout
    if result.returncode != 0 or not isinstance(out, str):
        return None
    lines = out.strip().splitlines()
    return lines[0].strip() if lines else None


def _prefix_in_dir(prefix: str, directory: str) -> bool:
    """Is ``prefix`` inside ``directory``? Separator- and case-insensitive so a
    Windows ``C:\\...\\uv\\tools`` compares the same way on any platform."""
    def norm(p: str) -> str:
        return p.replace("\\", "/").rstrip("/").casefold()
    d = norm(directory)
    return bool(d) and norm(prefix).startswith(d + "/")


def _detect_install_method() -> str:
    """``uv-tool`` | ``pipx`` | ``venv`` | ``pip`` for the running interpreter."""
    prefix = sys.prefix
    if _has_uv_receipt(prefix):
        return "uv-tool"
    if "pipx" in prefix:
        return "pipx"
    if prefix == sys.base_prefix:
        return "pip"
    # A uv tool env without a receipt: fall back to uv's own tool directory.
    tool_dir = _uv_tool_dir()
    if tool_dir and _prefix_in_dir(prefix, tool_dir):
        return "uv-tool"
    return "venv"


def _has_pip() -> bool:
    """Does this interpreter have pip? (uv-created venvs ship without it.)"""
    import importlib.util
    return importlib.util.find_spec("pip") is not None


def _mcp_install_plan(method: str, python: str) -> tuple[list, str | None]:
    """``(command, blocker)`` to install the ``mcp`` dependency (#41).

    ``command`` is what the hint prints and ``--install-deps`` runs. ``blocker``
    is set when ``--install-deps`` cannot work here, and says why.
    """
    import shutil
    if method == "pipx":
        return ["pipx", "inject", "moolmesh", MCP_SPEC], None
    uv_pip = ["uv", "pip", "install", "--python", python, MCP_SPEC]
    if method == "uv-tool":
        if shutil.which("uv"):
            return uv_pip, None
        return (["uv", "tool", "install", "--with", MCP_SPEC, "moolmesh", "--force"],
                "'uv' is not in PATH — put it on PATH, then run the command above.")
    if _has_pip():
        return [python, "-m", "pip", "install", MCP_SPEC], None
    ensurepip = _display_cmd([python, "-m", "ensurepip", "--upgrade"])
    return uv_pip, ("This environment has no pip (uv-created venvs ship without it), "
                    "so 'python -m pip install' cannot work here. Run the command "
                    f"above with uv, or bootstrap pip first: {ensurepip}")


def cmd_mcp_setup(args: argparse.Namespace) -> None:
    import json
    import platform
    import shutil
    import subprocess
    import sys

    target = getattr(args, "target", "claude-code")

    # ── Detect install method ──────────────────────────────────────
    # sys.executable is already the interpreter of the pipx / uv-tool / venv
    # environment that has `hub` installed (and is Windows-correct).
    method = _detect_install_method()
    python = sys.executable
    dry_run = getattr(args, "dry_run", False)

    # ── Build the MCP config ───────────────────────────────────────
    # Module form, never `uv run <script>`: uv runs a loose script in an
    # ephemeral env without the `hub` package → ImportError (#38).
    server_cmd = [python, "-m", "hub.mcp_server"]

    print(bold("MoolMesh MCP Setup\n"))
    print(f"  Python:    {python}")
    print(f"  Server:    {' '.join(server_cmd)}")
    print(f"  Install:   {method}")
    print()

    # ── Check mcp dependency ───────────────────────────────────────
    try:
        subprocess.run(
            [str(python), "-c", "import mcp"],
            capture_output=True, check=True, timeout=10,
        )
        mcp_available = True
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        mcp_available = False

    if not mcp_available:
        print(yellow("  ⚠ The 'mcp' package is not installed in this environment."))
        inject_cmd, blocker = _mcp_install_plan(method, python)
        print(f"  Run:  {bold(_display_cmd(inject_cmd))}")
        print()

        if getattr(args, "install_mcp", False):
            if blocker:
                print(red(f"  ✗ --install-deps cannot install here: {blocker}"))
                sys.exit(1)
            if dry_run:
                # Show what a real run would do next, as if the install worked.
                print(dim(f"  Dry run — would run: {_display_cmd(inject_cmd)}"))
                print()
                mcp_available = True
            else:
                print(dim(f"  Running: {_display_cmd(inject_cmd)}"))
                try:
                    subprocess.run(inject_cmd, check=True, timeout=120)
                    mcp_available = True
                    print(green("  ✓ mcp installed successfully.\n"))
                except FileNotFoundError:
                    print(red(f"  ✗ Failed: '{inject_cmd[0]}' not found in PATH"))
                    sys.exit(1)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                    print(red(f"  ✗ Failed: {exc}"))
                    sys.exit(1)
        else:
            if blocker:
                print(dim(f"  {blocker}"))
            else:
                print(dim("  Use --install-deps to install it automatically."))
            print()

    if not mcp_available:
        return

    config_block = {
        "command": server_cmd[0],
        "args": server_cmd[1:],
    }

    # ── Target: claude-code ────────────────────────────────────────
    if target == "claude-code":
        claude_bin = shutil.which("claude")
        if claude_bin:
            _register_claude_code(
                claude_bin, server_cmd, config_block,
                dry_run=getattr(args, "dry_run", False),
            )
        else:
            print(yellow("  'claude' CLI not found in PATH."))
            print(dim("  Add this to ~/.claude.json under mcpServers:"))
            _print_mcp_json(config_block)

    # ── Target: JSON-config clients ───────────────────────────────
    elif target in ("claude-desktop", "cursor", "qwen", "antigravity"):
        config_path = _mcp_config_path(target, platform.system())
        if not config_path:
            print(red(f"  Unsupported platform: {platform.system()}"))
            _print_mcp_json(config_block)
            return
        client_names = {"claude-desktop": "Claude Desktop", "cursor": "Cursor",
                        "qwen": "Qwen CLI", "antigravity": "Antigravity"}
        _write_mcp_json_config(config_path, config_block, client_names[target], args)

    # ── Target: opencode (different JSON schema) ───────────────────
    elif target == "opencode":
        config_path = _mcp_config_path(target, platform.system())
        if not config_path:
            print(red(f"  Unsupported platform: {platform.system()}"))
            return
        oc_block = {
            "type": "local",
            "command": [config_block["command"]] + config_block["args"],
            "enabled": True,
        }
        _write_opencode_mcp(config_path, oc_block, args)

    # ── Target: codex (TOML format) ────────────────────────────────
    elif target == "codex":
        config_path = _mcp_config_path(target, platform.system())
        if not config_path:
            print(red(f"  Unsupported platform: {platform.system()}"))
            return
        _write_codex_mcp(config_path, server_cmd, args)

    # ── Target: json (just print) ──────────────────────────────────
    elif target == "json":
        _print_mcp_json(config_block)

    print()


_SHELL_SPECIAL = frozenset(" \t<>|&^;()$`\"'")


def _quote(arg: str, force: bool = False) -> str:
    """Double-quote ``arg`` for display if a shell would misread it.

    Double quotes work in POSIX shells, cmd and PowerShell. Display only — the
    subprocess argv lists stay unquoted.
    """
    if force or not arg or any(c in _SHELL_SPECIAL for c in arg):
        return '"' + arg.replace('"', '\\"') + '"'
    return arg


def _display_cmd(argv: list) -> str:
    """An argv as a pasteable shell line (``<``/``>`` in specs get quoted)."""
    return " ".join(_quote(str(a)) for a in argv)


def _claude_mcp_add_argv(claude_bin: str, server_cmd: list) -> list:
    """``claude mcp add`` argv: all options before the name, ``--`` right
    before the server command. Without it claude takes ``-m`` as its own
    option and fails with "unknown option '-m'" (#71)."""
    return [claude_bin, "mcp", "add", "--scope", "user", "--transport", "stdio",
            "moolmesh", "--", *server_cmd]


def _claude_mcp_add_line(server_cmd: list) -> str:
    """The pasteable ``claude mcp add`` line, interpreter path always quoted."""
    head = _claude_mcp_add_argv("claude", [])
    tail = [_quote(server_cmd[0], force=True)] + [_quote(str(a)) for a in server_cmd[1:]]
    return " ".join([_display_cmd(head)] + tail)


def _register_claude_code(
    claude_bin: str, server_cmd: list, config_block: dict, dry_run: bool,
) -> None:
    """Register moolmesh in Claude Code at user scope (#71).

    ``claude mcp add`` fails when the name already exists, so a present
    registration is removed first. If the add then fails the user is left with
    nothing: say so loudly, print the exact manual command and exit non-zero.
    ``dry_run`` only reads state (``~/.claude.json``) — it never spawns remove/add.
    """
    import subprocess

    remove_cmd = [claude_bin, "mcp", "remove", "moolmesh", "-s", "user"]
    add_cmd = _claude_mcp_add_argv(claude_bin, server_cmd)
    add_line = _claude_mcp_add_line(server_cmd)
    already = _claude_code_has_mcp_user(claude_bin, "moolmesh")

    if dry_run:
        print(bold("  Dry run — no changes made."))
        if already:
            print(dim("  Existing user-scope registration found: it would be replaced."))
        print(dim("  Would run:"))
        if already:
            print(f"    {_display_cmd(['claude'] + remove_cmd[1:])}")
        print(f"    {add_line}")
        _print_mcp_json(config_block)
        return

    removed = False
    if already:
        print(dim("  Replacing existing user-scope registration."))
        try:
            removed = subprocess.run(
                remove_cmd, capture_output=True, timeout=15,
            ).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            removed = False
        if not removed:
            print(yellow("  ⚠ Could not remove the existing registration — "
                         "the add below may be rejected."))

    print(dim(f"  Registering via: {add_line}"))
    try:
        result = subprocess.run(add_cmd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0:
        verb = "updated" if already else "registered"
        print(green(f"  ✓ MCP server 'moolmesh' {verb} globally in Claude Code."))
        return

    detail = ("" if result is None
              else result.stderr.strip() or result.stdout.strip())
    if removed:
        print(red("  ✗ claude mcp add failed — the previous registration was "
                  "removed and could not be re-added."))
        if detail:
            print(dim(f"    {detail}"))
        print("  Re-add it manually:")
        print(f"    {add_line}")
        _print_mcp_json(config_block)
        sys.exit(1)

    if result is None:
        print(yellow("  ⚠ Could not run 'claude mcp add'."))
    else:
        print(yellow(f"  ⚠ claude mcp add returned: {detail}"))
        print(dim("  You can add it manually — config shown below."))
    _print_mcp_json(config_block)


def _mcp_config_path(target: str, system: str):
    from pathlib import Path
    import os
    if target == "claude-desktop":
        if system == "Darwin":
            return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        if system == "Linux":
            return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"
        if system == "Windows":
            appdata = os.environ.get("APPDATA", "")
            return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
    elif target == "cursor":
        return Path.home() / ".cursor" / "mcp.json"
    elif target == "qwen":
        # TODO: Windows path unverified — may need %APPDATA%\Qwen\ instead of ~/.qwen/
        return Path.home() / ".qwen" / "settings.json"
    elif target == "opencode":
        # TODO: Windows path unverified — may need %APPDATA%\opencode\ instead of ~/.config/opencode/
        return Path.home() / ".config" / "opencode" / "opencode.json"
    elif target == "codex":
        return Path.home() / ".codex" / "config.toml"
    elif target == "antigravity":
        # Antigravity (#77.2): stdio servers under ``mcpServers``.
        return Path.home() / ".gemini" / "config" / "mcp_config.json"
    return None


def _write_mcp_json_config(config_path, config_block: dict, client_name: str, args) -> None:
    import json
    from hub.colors import green, yellow, red, dim

    if getattr(args, "dry_run", False):
        print(f"  Config file: {config_path}")
        print(dim("  Would add:"))
        _print_mcp_json(config_block)
        return

    existing: dict = {}
    if config_path.exists():
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            # The file is the user's: leave it untouched and say how to add the
            # server by hand. Non-zero because the registration did not happen.
            # A JSONC file (comments, trailing commas) lands here too: the
            # stdlib cannot round-trip its comments, so it is never rewritten.
            print(red(f"  ✗ Cannot parse {config_path}: {exc}"))
            print(dim("  It may contain comments or trailing commas (JSONC), which"
                      " MoolMesh cannot preserve."))
            print(dim(f"  Left {config_path} unchanged. Add manually:"))
            _print_mcp_json(config_block)
            sys.exit(1)
        if not isinstance(existing, dict) or not isinstance(
                existing.get("mcpServers", {}), dict):
            print(red(f"  ✗ Unexpected structure in {config_path}"
                      " (expected an object with an \"mcpServers\" object)."))
            print(dim(f"  Left {config_path} unchanged. Add manually:"))
            _print_mcp_json(config_block)
            sys.exit(1)

    mcp_servers = existing.setdefault("mcpServers", {})
    if mcp_servers.get("moolmesh") == config_block:
        # Idempotent: an identical entry is left as is (file not rewritten).
        print(green(f"  ✓ Already configured in {config_path}"))
        return
    already = "moolmesh" in mcp_servers
    if already:
        print(yellow(f"  ⚠ 'moolmesh' already exists in {client_name} config."))
        print(dim("  Overwriting with updated config."))
        print()
    mcp_servers["moolmesh"] = config_block
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    verb = "Updated" if already else "Written to"
    print(green(f"  ✓ {verb} {config_path}"))
    print(dim(f"  Restart {client_name} to load the new server."))


def _write_opencode_mcp(config_path, oc_block: dict, args) -> None:
    import json
    from hub.colors import green, yellow, red, dim

    if getattr(args, "dry_run", False):
        print(f"  Config file: {config_path}")
        print(dim("  Would add:"))
        print(json.dumps({"mcp": {"moolmesh": oc_block}}, indent=2))
        return

    existing: dict = {}
    if config_path.exists():
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            print(red(f"  ✗ Cannot parse {config_path}: {exc}"))
            print(dim(f"  Left {config_path} unchanged. Add under \"mcp\" manually:"))
            print(json.dumps({"mcp": {"moolmesh": oc_block}}, indent=2))
            sys.exit(1)

    mcp = existing.setdefault("mcp", {})
    already = "moolmesh" in mcp
    if already:
        print(yellow("  ⚠ 'moolmesh' already exists in OpenCode config."))
        print(dim("  Overwriting with updated config."))
        print()
    mcp["moolmesh"] = oc_block
    config_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    verb = "Updated" if already else "Written to"
    print(green(f"  ✓ {verb} {config_path}"))
    print(dim("  Restart OpenCode to load the new server."))


def _toml_str(s: str) -> str:
    """Encode s as a TOML basic string (#38).

    A JSON string literal is a valid TOML basic string here: backslashes and
    quotes get escaped, so a Windows path is not read as invalid escapes.
    ASCII-only output, so it's safe whatever encoding write_text uses.
    """
    import json
    return json.dumps(s)


def _codex_mcp_entry(server_cmd: list) -> str:
    entry = f"[mcp_servers.moolmesh]\ncommand = {_toml_str(server_cmd[0])}\n"
    if len(server_cmd) > 1:
        args_str = ", ".join(_toml_str(a) for a in server_cmd[1:])
        entry += f"args = [{args_str}]\n"
    return entry


def _write_codex_mcp(config_path, server_cmd: list, args) -> None:
    from hub.colors import green, yellow, red, dim

    entry = _codex_mcp_entry(server_cmd)
    shown = "".join(f"  {line}\n" for line in entry.splitlines())

    if getattr(args, "dry_run", False):
        print(f"  Config file: {config_path}")
        print(dim("  Would add:"))
        print(f"\n{shown}")
        return

    try:
        content = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    except (UnicodeDecodeError, OSError) as exc:
        # Appending to a file we could not read would rewrite it blind.
        print(red(f"  ✗ Cannot read {config_path}: {exc}"))
        print(dim(f"  Left {config_path} unchanged. Add manually:"))
        print(f"\n{shown}")
        sys.exit(1)
    already = "mcp_servers.moolmesh" in content

    if already:
        print(yellow("  ⚠ 'moolmesh' already exists in Codex config."))
        print(dim("  Check ~/.codex/config.toml and update manually:"))
        print(f"\n{shown}")
        return

    config_path.write_text(content + "\n" + entry, encoding="utf-8")
    print(green(f"  ✓ Written to {config_path}"))
    print(dim("  Restart Codex to load the new server."))


def _claude_code_has_mcp_user(claude_bin: str, name: str) -> bool:
    import json
    from pathlib import Path
    claude_json = Path.home() / ".claude.json"
    try:
        data = json.loads(claude_json.read_text(encoding="utf-8"))
        return name in data.get("mcpServers", {})
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError, OSError):
        return False


def _print_mcp_json(config_block: dict) -> None:
    import json
    wrapper = {"mcpServers": {"moolmesh": config_block}}
    print()
    print(json.dumps(wrapper, indent=2))
    print()


def cmd_install(args: argparse.Namespace) -> None:
    import sys
    from pathlib import Path

    # Use the venv's Python, not the resolved base interpreter
    venv_python = Path(sys.prefix) / "bin" / "python"
    if not venv_python.exists():
        venv_python = Path(sys.executable).resolve()

    local_bin = Path.home() / ".local" / "bin"
    target = local_bin / "mool"

    local_bin.mkdir(parents=True, exist_ok=True)

    wrapper = f"""#!/bin/sh
exec "{venv_python}" -m hub.cli "$@"
"""
    target.write_text(wrapper)
    target.chmod(0o755)

    print(green(f"Installed: {target}"))

    # Check if ~/.local/bin is in PATH
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    if str(local_bin) not in path_dirs and str(local_bin.resolve()) not in path_dirs:
        shell = os.environ.get("SHELL", "")
        if "zsh" in shell:
            rc = "~/.zshrc"
        elif "bash" in shell:
            rc = "~/.bashrc"
        else:
            rc = "your shell rc file"
        print()
        print(yellow(f"  ~/.local/bin is not in your PATH."))
        print(f"  Add this line to {rc}:")
        print(f'    export PATH="$HOME/.local/bin:$PATH"')
        print(f"  Then restart your terminal.")
    else:
        print(dim("  ~/.local/bin is already in PATH — ready to use."))


def main() -> None:
    # UTF-8 en Windows antes de imprimir nada (issue #31).
    _configure_stdio_encoding()

    # Raise fd limit — some OS defaults (e.g. macOS 256) are too low for SQLite + many session files
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < 4096:
            resource.setrlimit(resource.RLIMIT_NOFILE, (4096, hard))
    except (ImportError, ValueError, OSError):
        pass

    parser = argparse.ArgumentParser(
        prog="mool",
        description="MoolMesh — the context mesh for autonomous agents",
    )
    parser.add_argument("--version", action="store_true", help="Show version and exit")
    subparsers = parser.add_subparsers(dest="command")

    # dashboard
    dash = subparsers.add_parser("dashboard", help="Start live dashboard")
    dash.add_argument("--port", type=int, default=None,
                      help="Server port; pinned if given (default: 5200)")
    dash.add_argument("--host", default="localhost", help="Server host (default: localhost)")
    dash.add_argument("--project", help="Filter to project name (substring match)")
    dash.add_argument("--providers", help="Comma-separated providers: claude,codex,qwen,opencode,cursor,pi,antigravity")
    dash.add_argument("--no-harvest", action="store_true",
                      help="Serve screens and API from stored data only; no watchers or harvesters")
    dash.add_argument("--log-level", default="INFO",
                      choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                      help="Logging level (default: INFO)")

    # daemon
    daemon = subparsers.add_parser("daemon", help="Run dashboard as background service")
    daemon_sub = daemon.add_subparsers(dest="daemon_command")

    d_start = daemon_sub.add_parser("start", help="Start daemon")
    d_start.add_argument("--port", type=int, default=None,
                         help="Server port; pinned if given (default: 5200)")
    d_start.add_argument("--host", default="localhost", help="Server host (default: localhost)")
    d_start.add_argument("--project", help="Filter to project name")
    d_start.add_argument("--providers", help="Comma-separated providers")
    d_start.add_argument("--no-harvest", action="store_true",
                         help="Serve screens and API from stored data only; no watchers or harvesters")
    d_start.add_argument("--foreground", action="store_true",
                         help="Stay in the foreground instead of double-forking")

    daemon_sub.add_parser("stop", help="Stop daemon")
    daemon_sub.add_parser(
        "status", help="Show daemon status (exit 1 when a watcher is degraded)"
    )

    d_install = daemon_sub.add_parser(
        "install",
        help="Start the daemon at login (launchd / systemd --user / Task Scheduler)",
    )
    d_install.add_argument("--host", default="localhost",
                           help="Host the supervised daemon binds (default: localhost)")
    d_install.add_argument("--port", type=int, default=5200,
                           help="Port the supervised daemon binds (default: 5200)")
    d_install.add_argument("--dry-run", action="store_true",
                           help="Show the file and commands without writing or running anything")
    d_install.add_argument("--force", action="store_true",
                           help="Replace a hand-written registration (backed up first)")
    d_uninstall = daemon_sub.add_parser(
        "uninstall", help="Remove the autostart created by `mool daemon install`"
    )
    d_uninstall.add_argument("--dry-run", action="store_true",
                             help="Show what would be removed without doing it")

    d_restart = daemon_sub.add_parser("restart", help="Restart daemon")
    d_restart.add_argument("--port", type=int, default=None,
                           help="Server port; pinned if given (default: 5200)")
    d_restart.add_argument("--host", default="localhost", help="Server host (default: localhost)")
    d_restart.add_argument("--project", help="Filter to project name")
    d_restart.add_argument("--providers", help="Comma-separated providers")
    d_restart.add_argument("--no-harvest", action="store_true",
                           help="Serve screens and API from stored data only; no watchers or harvesters")
    d_restart.add_argument("--foreground", action="store_true",
                           help="Stay in the foreground instead of double-forking")

    # status (shortcut for daemon status)
    st = subparsers.add_parser("status", help="Show daemon status")
    st.add_argument("--json", action="store_true", dest="json_output", help="Output as JSON")

    # report
    rep = subparsers.add_parser("report", help="Generate batch analysis report")
    rep.add_argument("mode", nargs="?", default=None, choices=["auto"],
                     help="'auto': generate to ~/.moolmesh/reports/YYYY-MM-DD/")
    rep.add_argument("--project", help="Filter to project name (substring match)")
    rep.add_argument("--provider", choices=["claude", "codex", "qwen", "opencode", "cursor", "pi", "antigravity"], help="Filter by provider")
    rep.add_argument("--output", help="Output directory (default: reports/)")
    rep.add_argument("--daily", action="store_true", help="Only generate day-level reports (for auto mode)")
    rep.add_argument("--complete", action="store_true",
                     help="Full-content mode: no truncation, all messages, all operations")

    # discover
    disc = subparsers.add_parser("discover", help="List discovered projects")
    disc.add_argument("--provider", choices=["claude", "codex", "qwen", "opencode", "cursor", "pi", "antigravity"], help="Filter by provider")
    disc.add_argument("--json", action="store_true", dest="json_output", help="Output as JSON")

    # backfill
    bf = subparsers.add_parser(
        "backfill",
        help="Import historical session files (claude, codex, qwen, pi, antigravity) into EventStore",
    )
    bf.add_argument("--provider", choices=["claude", "codex", "qwen", "pi", "antigravity", "all"], default="all",
                    help="Provider to ingest (default: all file-based providers)")
    bf.add_argument("--since", metavar="YYYY-MM-DD",
                    help="Only files modified on/after this local date")
    bf.add_argument("--dry-run", action="store_true",
                    help="Count what would be processed (files, bytes); write nothing")
    bf.add_argument("--limit", type=int, metavar="N",
                    help="Process at most N files with new data, then stop (re-run continues)")
    bf.add_argument("--verbose", action="store_true",
                    help="List processed/skipped files (masked under hide_project_names)")
    bf.add_argument("--reparse", choices=["codex", "opencode"],
                    help="Re-ingest sessions with the current parser (backs up events.db); "
                         "opencode re-reads every session in opencode.db")
    bf.add_argument("--yes", action="store_true",
                    help="Confirm --reparse (without it, --reparse only simulates)")
    bf.add_argument("--full", action="store_true", help=argparse.SUPPRESS)  # legacy no-op

    # digest (L3 narratives)
    digest_parser = subparsers.add_parser(
        "digest", help="Daily and weekly repo digest tools")
    digest_sub = digest_parser.add_subparsers(dest="digest_command")
    dg_bf = digest_sub.add_parser(
        "backfill",
        help="Generate missing L3 digests for past days or complete weeks")
    dg_bf.add_argument("--since", required=True, metavar="ND|NW|YYYY-MM-DD",
                       help="Range ending yesterday (local day): 60d, Nw or a date")
    dg_bf.add_argument("--repo", metavar="OWNER/REPO",
                       help="Only this repo (owner/repo, name or path)")
    dg_bf.add_argument("--period", choices=["daily", "weekly"], default="daily",
                       help="Digest period (default: daily)")
    dg_bf.add_argument("--dry-run", action="store_true",
                       help="List what would be generated and estimate time; "
                            "no LLM calls, no writes")
    dg_bf.add_argument("--max-concurrent", type=int, default=1, metavar="N",
                       help="Max concurrent requests per server in this "
                            "backfill (default: 1)")

    dg_exp = digest_sub.add_parser(
        "export",
        help="Export already-saved digests to Markdown and JSON (no LLM calls)",
        description="Exports the digests already stored in daily_digests for a "
                    "range of local days, per repo, as DIR/<repo>/<period>-"
                    "<date>.md and .json (schema moolmesh.digest.v1; "
                    "docs/DIGEST-EXPORT.md). Never calls the LLM and never "
                    "generates digests. Writes atomically, is idempotent by "
                    "content hash and masks repo/owner names under "
                    "hide_project_names.")
    dg_exp.add_argument("--since", required=True, metavar="ND|NW|YYYY-MM-DD",
                        help="Range start (local day): 60d, Nw or a date")
    dg_exp.add_argument("--until", metavar="ND|NW|YYYY-MM-DD", default=None,
                        help="Range end (local day, inclusive): 60d, Nw or a "
                             "date (default: yesterday)")
    dg_exp.add_argument("--period", choices=["daily", "weekly"], default="daily",
                        help="Digest period (default: daily)")
    dg_exp.add_argument("--repo", metavar="OWNER/REPO",
                        help="Only this repo (owner/repo, name or path)")
    dg_exp.add_argument("--dir", required=True, metavar="DIR",
                        help="Output directory (DIR/<repo>/<period>-<date>.md|json)")
    dg_exp.add_argument("--min-level", dest="min_level", type=int, default=3,
                        metavar="N",
                        help="Minimum digest level to export, 1-3 (default: 3)")

    # repo (con sub-subcommands)
    repo_parser = subparsers.add_parser("repo", help="Manage monitored git repositories")
    repo_sub = repo_parser.add_subparsers(dest="repo_command")

    repo_add = repo_sub.add_parser("add", help="Register a repository")
    repo_add.add_argument("path", nargs="?", default=".", help="Path to git repo (default: current directory)")
    repo_add.add_argument("--days", type=int, default=14, metavar="N",
                          help="Days of history to ingest (default: 14)")
    repo_add.add_argument("--all", dest="all_history", action="store_true",
                          help="Ingest full history (ignores --days)")
    repo_add.add_argument("--no-github", action="store_true",
                           help="Don't poll GitHub API for this repo")
    repo_add.add_argument("--board", action="store_true",
                          help="Issues-only backlog (kind = \"board\"): no git, "
                               "only the GitHub issues sync. PATH may be "
                               "owner/repo (no local clone needed)")
    repo_add.add_argument("--remote", action="store_true",
                          help="Code repo followed only through the GitHub API "
                               "(kind = \"remote\"): PATH is owner/repo, no "
                               "clone, no git history; issues, PRs and PR "
                               "stats are synced")
    repo_add.add_argument("--owner", metavar="OWNER",
                          help="Register every repo of an organization or a "
                               "personal account as remote-only (#94)")
    repo_add.add_argument("--include", action="append", metavar="PATTERN",
                          default=None,
                          help="With --owner: only repos whose name matches "
                               "this glob (repeatable, case-insensitive)")
    repo_add.add_argument("--dry-run", action="store_true",
                          help="With --owner: list the repos without "
                               "registering them")
    repo_add.add_argument("--limit", type=int, default=300, metavar="N",
                          help="With --owner: at most N repos listed "
                               "(default: 300)")

    repo_sub.add_parser("list", help="List registered repositories")

    repo_rm = repo_sub.add_parser("remove", help="Unregister a repository")
    repo_rm.add_argument("path", nargs="?", default=".", help="Path to repo (default: current directory)")

    repo_sync = repo_sub.add_parser("sync", help="Re-ingest commit history")
    repo_sync.add_argument("path", nargs="?", default=".", help="Path to git repo (default: current directory)")
    repo_sync.add_argument("--days", type=int, default=14, metavar="N",
                           help="Days of history to ingest (default: 14)")
    repo_sync.add_argument("--all", dest="all_history", action="store_true",
                           help="Ingest full history")
    repo_sync.add_argument("--all-registered", dest="all_registered",
                           action="store_true",
                           help="Sync every registered repo in one pass (#59); "
                                "with --all, full history + full issues/PRs backfill")
    repo_sync.add_argument("--no-github", action="store_true",
                           help="Skip the GitHub issues/PRs backfill with --all")

    repo_prs = repo_sub.add_parser(
        "backfill-pr-stats",
        help="Fetch +/-, changed files and closed issues of cached PRs",
        description="Fetch additions, deletions, changed files and closing "
                    "issue references (owner/repo#n) for PRs already in the "
                    "GitHub cache that have no stats yet. The daemon fills "
                    "new/updated PRs on its own; this covers the older ones. "
                    "Resumable: each run only asks for PRs still missing "
                    "stats, newest first, one GraphQL call per 25 PRs.")
    repo_prs.add_argument("path", nargs="?", default=".",
                          help="Path to git repo (default: current directory)")
    repo_prs.add_argument("--all-registered", dest="all_registered",
                          action="store_true",
                          help="Every registered GitHub-enabled repo")
    repo_prs.add_argument("--limit", type=int, default=200, metavar="N",
                          help="Max PRs to fetch in this run, across repos "
                               "(default: 200; rerun to continue)")

    repo_ev = repo_sub.add_parser(
        "backfill-issue-events",
        help="Fetch timeline and GraphQL status history of cached issues and PRs",
        description="Read the GitHub REST timeline (closed, reopened and "
                    "Project status/column changes) and the GraphQL Project "
                    "status history (ProjectV2ItemStatusChangedEvent) of "
                    "cached issues and PRs with actor, date, project, "
                    "previous/new value and provenance. Paginated and "
                    "resumable: each run asks elements without a timeline "
                    "marker or with a synced marker whose GraphQL status "
                    "read is still pending, with Projects movement first and "
                    "then newest first. Idempotent: reading "
                    "twice never duplicates. Before marking 404/410 elements "
                    "gone it checks the repo: an inaccessible repo (HTTP "
                    "403/404) leaves everything pending, is reported once and "
                    "does not fail the run (exit 0); an element or "
                    "access-check failure exits 1.")
    repo_ev.add_argument("path", nargs="?", default=".",
                         help="Path to git repo (default: current directory)")
    repo_ev.add_argument("--all-registered", dest="all_registered",
                         action="store_true",
                         help="Every registered GitHub-enabled repo")
    mode_ev = repo_ev.add_mutually_exclusive_group()
    mode_ev.add_argument("--missing", dest="missing_only",
                         action="store_true",
                         help="Only elements whose timeline/status history is "
                              "still pending, Projects movement first "
                              "(default)")
    mode_ev.add_argument("--all", dest="all_items", action="store_true",
                         help="Every cached element, least recently read first "
                              "(a rolling full re-read; resumable over runs)")
    repo_ev.add_argument("--limit", type=int, default=100, metavar="N",
                         help="Max elements to read in this run, across repos "
                              "(default: 100; rerun to continue)")
    repo_ev.add_argument("--pause", type=float, default=0.0, metavar="SECONDS",
                         help="Pause between elements to pace the API calls "
                              "(seconds; default: 0)")

    # snapshot (versioned export, #82)
    snap_parser = subparsers.add_parser(
        "snapshot", help="Versioned, deterministic snapshot export (JSON)")
    snap_sub = snap_parser.add_subparsers(dest="snapshot_command")
    snap_export = snap_sub.add_parser(
        "export", help="Export one repo's snapshot for a range of local days",
        description="Issues opened/closed, totals at the cut, merged PRs with "
                    "their stats and a freshness field for local days "
                    "SINCE..UNTIL ([user] timezone), as schema v1 "
                    "(docs/schema/snapshot.v1.md). Same range + same data = "
                    "byte-identical output. A range the last GitHub sync does "
                    "not cover exits 3 unless --allow-incomplete.")
    snap_export.add_argument("--repo", required=True, metavar="OWNER/REPO")
    snap_export.add_argument("--since", required=True, metavar="YYYY-MM-DD",
                             help="First local day (inclusive)")
    snap_export.add_argument("--until", required=True, metavar="YYYY-MM-DD",
                             help="Last local day (inclusive)")
    snap_export.add_argument("--format", choices=["json"], default="json")
    snap_export.add_argument("--output", "-o", metavar="FILE",
                             help="Write to FILE atomically instead of stdout")
    snap_export.add_argument("--allow-incomplete", dest="allow_incomplete",
                             action="store_true",
                             help="Export a range the last sync does not cover "
                                  "(marked freshness.complete = false)")

    # activity export (E20 change 5)
    activity_parser = subparsers.add_parser(
        "activity", help="Versioned activity export (issues, PRs, boards, links, history)")
    activity_sub = activity_parser.add_subparsers(dest="activity_command")
    act_export = activity_sub.add_parser(
        "export",
        help="Export activity for a range of local days (activity.v1)",
        description="Deterministic JSON with the issues and PRs active in a "
                    "range of local days ([user] timezone), their Projects v2 "
                    "fields, extracted references and status history (REST "
                    "timeline, GraphQL and board diffs; "
                    "docs/schema/activity.v1.md). Read-only over github.db; "
                    "no GitHub API calls.")
    act_export.add_argument("--since", required=True, metavar="YYYY-MM-DD",
                            help="First local day (inclusive)")
    act_export.add_argument("--until", required=True, metavar="YYYY-MM-DD",
                            help="Last local day (inclusive)")
    act_export.add_argument("--repo", action="append", default=[],
                            metavar="OWNER/NAME",
                            help="Repo to export (repeatable); default: "
                                 "every registered repo")
    act_export.add_argument("--format", choices=["json"], default="json")
    act_export.add_argument("--output", "-o", metavar="FILE",
                            help="Write to FILE atomically instead of stdout")
    act_export.add_argument("--allow-incomplete", dest="allow_incomplete",
                            action="store_true",
                            help="Export a range the last sync does not cover "
                                 "(marked freshness.complete = false)")
    act_export.add_argument("--reference-sources", dest="reference_sources",
                            metavar="SOURCES", default=None,
                            help="Comma-separated reference origins to keep: "
                                 "title, body, comment, api (default: all)")

    # device identity + effort export (#140)
    dev_parser = subparsers.add_parser(
        "device", help="Opt-in device identity for the effort export")
    dev_sub = dev_parser.add_subparsers(dest="device_command")
    dev_init = dev_sub.add_parser(
        "init", help="Create ~/.moolmesh/device.json (random secret, mode 600)",
        description="Creates ~/.moolmesh/device.json: a random local secret "
                    "(never exported), an optional label and a hash of this "
                    "machine's identifier. Exports carry HMAC(secret, org), "
                    "a different id per organization. Keep the file out of "
                    "dotfile sync.")
    dev_init.add_argument("--label", metavar="TEXT",
                          help="Optional label shown in exports (e.g. laptop)")
    dev_init.add_argument("--reset", action="store_true",
                          help="Replace an existing file (new secret = new ids)")
    dev_show = dev_sub.add_parser(
        "show", help="Show the label, per-org ids and whether the file "
                     "belongs to this machine (never the secret)")
    dev_show.add_argument("--org", action="append", default=[], metavar="ORG",
                          help="Print the exported id for ORG (repeatable)")

    effort_parser = subparsers.add_parser(
        "effort", help="Per-device effort export for an organization (JSON)")
    effort_sub = effort_parser.add_subparsers(dest="effort_command")
    eff_export = effort_sub.add_parser(
        "export", help="Export sessions/touches per repo, local day and provider",
        description="One row per (repo, day, provider) for the LISTED repos "
                    "only (docs/schema/effort.v1.md). Refuses without a repo "
                    "list or without mool device init. Days are local days in "
                    "--timezone. Read-only; no GitHub API calls.")
    eff_export.add_argument("--org", required=True, metavar="ORG")
    eff_export.add_argument("--timezone", required=True, metavar="IANA",
                            help="Zone that defines the day (the org's, "
                                 "not this machine's)")
    eff_export.add_argument("--since", required=True, metavar="YYYY-MM-DD")
    eff_export.add_argument("--until", required=True, metavar="YYYY-MM-DD")
    eff_export.add_argument("--repo", action="append", default=[],
                            metavar="OWNER/NAME", help="Repo to include (repeatable)")
    eff_export.add_argument("--repos-from", dest="repos_from", metavar="FILE",
                            help="File with one OWNER/NAME per line (# comments)")
    eff_export.add_argument("--output", "-o", metavar="FILE",
                            help="Write to FILE atomically instead of stdout")

    # query (agent-friendly JSON output)
    query_parser = subparsers.add_parser("query", help="Query data as JSON (agent-friendly)")
    query_sub = query_parser.add_subparsers(dest="query_command")

    q_events = query_sub.add_parser("events", help="Recent events")
    q_events.add_argument("-n", "--limit", type=int, default=50, help="Max events (default: 50, max: 500)")

    q_sessions = query_sub.add_parser("sessions", help="Active sessions")
    q_sessions.add_argument("--hours", type=int, default=4, help="Lookback window in hours (default: 4)")

    q_tokens = query_sub.add_parser("tokens", help="Token usage by provider")
    q_tokens.add_argument("--provider", help="Filter by provider")
    q_tokens.add_argument("--since", help="ISO 8601 date (e.g. 2026-06-22)")

    q_tools = query_sub.add_parser("tools", help="Top tools used by agents")
    q_tools.add_argument("--project", help="Filter by project (substring)")
    q_tools.add_argument("--since", help="ISO 8601 date")
    q_tools.add_argument("-n", "--limit", type=int, default=20, help="Max results (default: 20)")

    q_search = query_sub.add_parser("search", help="Search events by text")
    q_search.add_argument("text", help="Text to search in event summaries")
    q_search.add_argument("--provider", help="Filter by provider")
    q_search.add_argument("--project", help="Filter by project (substring)")
    q_search.add_argument("--type", dest="event_type", help="Filter by event type")
    q_search.add_argument("--full", action="store_true", help="Search full text (slower)")
    q_search.add_argument("-n", "--limit", type=int, default=50, help="Max results (default: 50)")

    q_project = query_sub.add_parser("project", help="Project activity summary")
    q_project.add_argument("name", help="Project name (substring match)")
    q_project.add_argument("--since", help="ISO 8601 date")

    q_chain = query_sub.add_parser("chain", help="Session chain as JSON")
    q_chain.add_argument("session_id", help="Session ID to look up")

    # export
    p_export = subparsers.add_parser("export", help="Export session transcript")
    p_export.add_argument("session_id", help="Session ID to export")
    p_export.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_export.add_argument("--output", "-o", help="Output file path")

    # sessions
    sess = subparsers.add_parser("sessions", help="List sessions with metadata")
    sess.add_argument("--hours", type=int, default=24, help="Lookback window in hours (default: 24)")
    sess.add_argument("--provider", choices=["claude", "codex", "qwen", "opencode", "cursor", "pi", "antigravity"], help="Filter by provider")
    sess.add_argument("--branch", help="Filter by git branch (exact match)")
    sess.add_argument("--json", action="store_true", dest="json_output", help="Output as JSON")

    # link
    p_link = subparsers.add_parser("link", help="Link two related sessions")
    p_link.add_argument("source", help="Source session ID")
    p_link.add_argument("target", help="Target session ID")
    p_link.add_argument("--type", choices=["continues", "references", "reviews"], default="continues")

    # chain
    p_chain = subparsers.add_parser("chain", help="Show sessions linked to a session")
    p_chain.add_argument("session_id", help="Session ID to look up")
    p_chain.add_argument("--json", action="store_true", dest="json_output")

    # detect-links
    p_detect = subparsers.add_parser("detect-links", help="Detect temporal links between sessions")
    p_detect.add_argument("--session", help="Specific session ID to analyze")
    p_detect.add_argument("--hours", type=float, default=4.0, help="Time window in hours (default 4)")
    p_detect.add_argument("--auto", action="store_true", help="Automatically store detected links")
    p_detect.add_argument("--json", action="store_true", dest="json_output")

    # workspace (path→workspace attribution, issue #20)
    ws_parser = subparsers.add_parser(
        "workspace", help="Path→workspace attribution (recovers session↔project M:N)"
    )
    ws_sub = ws_parser.add_subparsers(dest="workspace_command")

    ws_sub.add_parser(
        "backfill",
        help="Populate workspace.db from existing events (read-only pass over events.db)",
    )

    ws_list = ws_sub.add_parser("list", help="List known workspaces")
    ws_list.add_argument("--json", action="store_true", dest="json_output")

    ws_session = ws_sub.add_parser("session", help="Workspaces a session touched")
    ws_session.add_argument("session_id", help="Session ID to look up")
    ws_session.add_argument("--provider", help="Filter by provider")
    ws_session.add_argument("--json", action="store_true", dest="json_output")

    ws_sessions = ws_sub.add_parser("sessions", help="Sessions that touched a workspace")
    ws_sessions.add_argument("workspace_key", help="Workspace key (see 'workspace list')")
    ws_sessions.add_argument("--json", action="store_true", dest="json_output")

    ws_touches = ws_sub.add_parser(
        "touches", help="Filesystem path-touches attributed to a workspace (#21)"
    )
    ws_touches.add_argument("workspace_key", help="Workspace key (see 'workspace list')")
    ws_touches.add_argument("--json", action="store_true", dest="json_output")

    ws_sub.add_parser(
        "rollup",
        help="Rebuild the machine-wide portfolio rollup (session+filesystem+git) (#22)",
    )

    ws_sub.add_parser(
        "classify",
        help="Classify workspaces into the #24 taxonomy (collapse harness, group)",
    )

    ws_portfolio = ws_sub.add_parser(
        "portfolio", help="Show the hot workspaces from the portfolio rollup (#22)"
    )
    ws_portfolio.add_argument("--since", help="ISO date lower bound (compares by day)")
    ws_portfolio.add_argument("--json", action="store_true", dest="json_output")
    ws_portfolio.add_argument(
        "--grouped", action="store_true",
        help="Hierarchical view: real projects with harness collapsed (#24)",
    )

    ws_delivery = ws_sub.add_parser(
        "delivery", help="Show delivery candidates (quiescence + a 2nd signal) (#22)"
    )
    ws_delivery.add_argument("--json", action="store_true", dest="json_output")

    # workspace root — manage marked filesystem roots (issue #21, opt-in)
    ws_root = ws_sub.add_parser(
        "root", help="Manage marked filesystem roots for the workspace watcher"
    )
    ws_root_sub = ws_root.add_subparsers(dest="root_command")

    ws_root_add = ws_root_sub.add_parser("add", help="Mark a folder as a workspace root")
    ws_root_add.add_argument("path", help="Absolute path to observe (opt-in; '/' allowed)")
    ws_root_add.add_argument(
        "--max-depth", type=int, default=None, dest="max_depth",
        help="Bound the recursive scan depth (default 6)",
    )
    ws_root_add.add_argument(
        "--exclude", action="append", default=None, dest="excludes",
        help="Extra directory name to prune (repeatable)",
    )

    ws_root_rm = ws_root_sub.add_parser("remove", help="Unmark a workspace root")
    ws_root_rm.add_argument("path", help="Path to stop observing")

    ws_root_sub.add_parser("list", help="List marked workspace roots")

    # mcp
    mcp_parser = subparsers.add_parser("mcp", help="MCP server management")
    mcp_sub = mcp_parser.add_subparsers(dest="mcp_command")

    mcp_setup = mcp_sub.add_parser("setup", help="Configure MCP server for an AI client")
    _mcp_targets = ["claude-code", "claude-desktop", "cursor", "codex", "qwen",
                    "opencode", "antigravity", "json"]
    mcp_setup.add_argument(
        "target", nargs="?", default="claude-code", choices=_mcp_targets,
        help="Target client (default: claude-code)",
    )
    # ``--target X`` is the same as the positional (#77.2: docs spell it so).
    mcp_setup.add_argument("--target", dest="target_opt", choices=_mcp_targets,
                           help=argparse.SUPPRESS)
    mcp_setup.add_argument("--install-deps", action="store_true", dest="install_mcp",
                           help="Auto-install the 'mcp' package if missing")
    mcp_setup.add_argument("--dry-run", action="store_true",
                           help="Show what would be written without modifying files")

    # tmux
    tmux_parser = subparsers.add_parser("tmux", help="Inspect tmux panes")
    tmux_sub = tmux_parser.add_subparsers(dest="tmux_command")
    tmux_status = tmux_sub.add_parser("status", help="Show tmux pane status")
    tmux_status.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Print the /api/tmux document as JSON")
    tmux_serve = tmux_sub.add_parser(
        "serve", help="Serve the tmux-only web view and API")
    tmux_serve.add_argument("--host", default="127.0.0.1",
                            help="Server host (default: 127.0.0.1)")
    tmux_serve.add_argument("--port", type=int, default=5201,
                            help="Server port (default: 5201)")
    tmux_demo = tmux_sub.add_parser(
        "demo", help="Create or remove a disposable fake tmux session")
    tmux_demo.add_argument("--stop", action="store_true",
                           help="Kill the mool-demo session")
    tmux_privacy = tmux_sub.add_parser(
        "privacy-check",
        help="Show how many panes each privacy term hides")
    tmux_privacy.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Print the privacy diagnostic as JSON")

    # doctor
    subparsers.add_parser("doctor", help="Run system diagnostics")

    # install
    subparsers.add_parser("install", help="Install mool command globally")

    args = parser.parse_args()

    if args.version:
        from hub import __version__
        print(f"moolmesh {__version__}")
        return

    match args.command:
        case "dashboard":
            cmd_dashboard(args)
        case "daemon":
            cmd_daemon(args)
        case "status":
            cmd_status(args)
        case "report":
            cmd_report(args)
        case "discover":
            cmd_discover(args)
        case "export":
            cmd_export(args)
        case "backfill":
            cmd_backfill(args)
        case "digest":
            if getattr(args, "digest_command", None) == "backfill":
                sys.exit(cmd_digest_backfill(args))
            if getattr(args, "digest_command", None) == "export":
                sys.exit(cmd_digest_export(args))
            digest_parser.print_help()
        case "repo":
            cmd_repo(args)
        case "query":
            cmd_query(args)
        case "snapshot":
            if getattr(args, "snapshot_command", None) == "export":
                sys.exit(cmd_snapshot_export(args))
            snap_parser.print_help()
        case "activity":
            if getattr(args, "activity_command", None) == "export":
                sys.exit(cmd_activity_export(args))
            activity_parser.print_help()
        case "device":
            if getattr(args, "device_command", None) in ("init", "show"):
                sys.exit(cmd_device(args))
            dev_parser.print_help()
        case "effort":
            if getattr(args, "effort_command", None) == "export":
                sys.exit(cmd_effort_export(args))
            effort_parser.print_help()
        case "workspace":
            cmd_workspace(args)
        case "sessions":
            cmd_sessions(args)
        case "link":
            cmd_link(args)
        case "chain":
            cmd_chain(args)
        case "detect-links":
            cmd_detect_links(args)
        case "mcp":
            if getattr(args, "mcp_command", None) == "setup":
                if getattr(args, "target_opt", None):
                    args.target = args.target_opt
                cmd_mcp_setup(args)
            else:
                mcp_parser.print_help()
        case "tmux":
            if getattr(args, "tmux_command", None) == "status":
                cmd_tmux_status(args)
            elif getattr(args, "tmux_command", None) == "serve":
                cmd_tmux_serve(args)
            elif getattr(args, "tmux_command", None) == "demo":
                cmd_tmux_demo(args)
            elif getattr(args, "tmux_command", None) == "privacy-check":
                cmd_tmux_privacy_check(args)
            else:
                tmux_parser.print_help()
        case "doctor":
            sys.exit(cmd_doctor(args))
        case "install":
            cmd_install(args)
        case _:
            parser.print_help()


def cmd_snapshot_export(args: argparse.Namespace) -> int:
    """``mool snapshot export`` (#82): stdout or an atomic --output file."""
    from hub.snapshot import SnapshotError, build_snapshot, dumps, write_atomic

    github_db = Path.home() / ".moolmesh" / "github.db"
    try:
        snap = build_snapshot(github_db, args.repo, args.since, args.until,
                              allow_incomplete=args.allow_incomplete)
    except SnapshotError as exc:
        print(f"mool snapshot export: {exc}", file=sys.stderr)
        return exc.exit_code
    text = dumps(snap)
    if args.output:
        write_atomic(args.output, text)
    else:
        sys.stdout.write(text)
    if not snap["freshness"]["complete"]:
        print("warning: the last sync does not cover the period "
              "(freshness.complete = false)", file=sys.stderr)
    return 0


def cmd_activity_export(args: argparse.Namespace) -> int:
    """``mool activity export`` (E20 change 5): stdout or atomic --output."""
    from hub.activity import (ActivityError, build_activity, dumps,
                              mask_activity_document)
    from hub.config import load_config
    from hub.snapshot import write_atomic

    github_db = Path.home() / ".moolmesh" / "github.db"
    config = load_config()
    try:
        doc = build_activity(
            github_db, args.since, args.until, repos=args.repo or None,
            allow_incomplete=getattr(args, "allow_incomplete", False),
            config=config,
            reference_sources=getattr(args, "reference_sources", None))
    except ActivityError as exc:
        print(f"mool activity export: {exc}", file=sys.stderr)
        return exc.exit_code
    if getattr(config, "hide_project_names", False):
        mask_activity_document(doc)
    text = dumps(doc)
    if args.output:
        write_atomic(args.output, text)
    else:
        sys.stdout.write(text)
    for repo in doc.get("repos", []):
        if not repo.get("freshness", {}).get("complete", True):
            print(f"warning: {repo['repo']['label']}: the last sync does not "
                  "cover the period (freshness.complete = false)",
                  file=sys.stderr)
    return 0


def cmd_device(args: argparse.Namespace) -> int:
    """``mool device init|show`` (#140). Never prints the secret."""
    from hub.device import (DeviceError, device_id, device_path,
                            fingerprint_matches, init_device, load_device, org_key)

    path = device_path()
    try:
        if args.device_command == "init":
            data = init_device(args.label, reset=args.reset)
            print(f"device identity created at {path} (mode 600)")
            print(f"  label: {data['label'] or '(no label)'}")
            print("  do not sync it between machines: a copy is detected and "
                  "the export refuses it")
            return 0
        data = load_device(check=False)
    except DeviceError as exc:
        print(f"mool device: {exc}", file=sys.stderr)
        return exc.exit_code
    match = fingerprint_matches(data)
    print(f"file:      {path}")
    print(f"label:     {data.get('label') or '(no label)'}")
    print(f"created:   {data.get('created_at') or '?'}")
    print(f"machine:   {'matches' if match else 'does NOT match (run mool device init --reset)'}")
    for org in args.org:
        print(f"id {org_key(org)}: {device_id(data['secret'], org)}")
    return 0 if match else 3


def cmd_effort_export(args: argparse.Namespace) -> int:
    """``mool effort export`` (#140): stdout or an atomic --output file."""
    from hub.device import DeviceError, load_device
    from hub.effort import EffortError, build_effort, dumps, read_repo_list
    from hub.snapshot import write_atomic

    base = Path.home() / ".moolmesh"

    def warn(msg: str) -> None:
        print(f"warning: {msg}", file=sys.stderr)

    try:
        repos = read_repo_list(args.repo, args.repos_from)
        if not repos:
            raise EffortError(
                "no_repo_list",
                "missing repo list: pass --repo OWNER/NAME (repeatable) or "
                "--repos-from FILE. Without a list nothing is exported.")
        device = load_device()
        doc = build_effort(
            events_db=base / "events.db", workspace_db=base / "workspace.db",
            github_db=base / "github.db", org=args.org,
            timezone_name=args.timezone, since=args.since, until=args.until,
            repos=repos, device=device, warn=warn)
    except (EffortError, DeviceError) as exc:
        print(f"mool effort export: {exc}", file=sys.stderr)
        return exc.exit_code
    text = dumps(doc)
    if args.output:
        write_atomic(args.output, text)
    else:
        sys.stdout.write(text)
    if doc["stale"]:
        warn("the daemon's data does not cover the whole period (stale = true); "
             "export again once it catches up")
    return 0


def cmd_export(args: argparse.Namespace) -> None:
    from hub.cache.event_store import EventStore

    store = EventStore()
    detail = store.get_session_detail(args.session_id)
    if not detail:
        print(red(f"Session not found: {args.session_id}"))
        store.close()
        return

    # Tree-shaped sessions (Pi /tree, Claude parentUuid): the active branch
    # only, in order; abandoned branches stay in events.db (#67).
    # Every event (#132): ``limit=-1`` lifts the 500-row default of the read
    # surface, which paginates; an export has no pages, so it is never cut.
    events = store.get_session_events(args.session_id, include_full_text=True,
                                      limit=-1, active_branch=True)
    store.close()
    if not events:
        print(yellow(f"No events found for session: {args.session_id}"))
        return

    if args.format == "json":
        import json as _json
        _write_export(_json.dumps({"session": detail, "events": events},
                                  default=str, indent=2), getattr(args, "output", None))
        return

    lines: list[str] = []
    title = detail.get("title") or detail.get("id", "Unknown")
    lines.append(f"# Session: {title}")
    lines.append("")
    provider = detail.get("provider", "")
    model = detail.get("model", "")
    branch = detail.get("git_branch", "")
    project = detail.get("project", "")
    meta_parts = []
    if provider:
        meta_parts.append(f"**Provider**: {provider}")
    if model:
        meta_parts.append(f"**Model**: {model}")
    if branch:
        meta_parts.append(f"**Branch**: {branch}")
    if project:
        meta_parts.append(f"**Project**: {project}")
    if meta_parts:
        lines.append(" | ".join(meta_parts))
        lines.append("")
    first = detail.get("first_event_at", "")
    last = detail.get("last_event_at", "")
    if first and last:
        lines.append(f"**Started**: {first} — **Ended**: {last}")
        lines.append("")
    lines.append("---")
    lines.append("")

    for ev in events:
        ts = ev.get("timestamp", "")
        ts_short = ts[11:19] if len(ts) >= 19 else ts
        event_type = ev.get("event_type", "")
        full_text = ev.get("full_text") or ev.get("summary", "")
        tool_name = ev.get("tool_name")

        if event_type == "user":
            lines.append(f"### [{ts_short}] User")
            lines.append("")
            lines.append(full_text)
        elif event_type == "assistant":
            lines.append(f"### [{ts_short}] Assistant")
            lines.append("")
            lines.append(full_text)
        elif event_type in ("tool_use", "tool_result") and tool_name:
            lines.append(f"### [{ts_short}] Tool: {tool_name}")
            file_path = ev.get("file_path", "")
            if file_path:
                lines.append(f"File: `{file_path}`")
            lines.append("")
            if full_text and full_text != ev.get("summary"):
                lines.append("```")
                lines.append(full_text)
                lines.append("```")
        elif event_type == "thinking":
            lines.append(f"### [{ts_short}] Thinking")
            lines.append("")
            lines.append(f"*{full_text}*")
        else:
            lines.append(f"### [{ts_short}] {event_type}")
            lines.append("")
            lines.append(full_text)

        lines.append("")

    _write_export("\n".join(lines), getattr(args, "output", None))


def _write_export(text: str, output: str | None) -> None:
    """Write an export to ``--output`` (any format, #132) or print it."""
    from pathlib import Path

    if output:
        Path(output).write_text(text, encoding="utf-8")
        print(green(f"Exported to {output}"))
    else:
        print(text)


# Read commands over events.db (#153): with no database yet (the daemon never
# ran) or one that cannot be read they answer with this JSON object on stdout
# and exit 1 — the ``no_data`` exit of ``snapshot``/``effort`` — never a
# traceback, and never create the file (every read is ``mode=ro``).
NO_DATA_EXIT = 1
_NO_DATA_HINT = "mool daemon start"


def _events_db_error(events_db: str) -> dict | None:
    """``None`` when events.db exists; else the #153 error object."""
    if os.path.isfile(events_db):
        return None
    return {"error": "no_data",
            "message": "no hay base de eventos todavía (el daemon nunca corrió)",
            "hint": _NO_DATA_HINT}


def _read_failed(exc: Exception) -> dict:
    return {"error": "db_unreadable",
            "message": f"no pude leer events.db ({exc.__class__.__name__}: {exc})",
            "hint": _NO_DATA_HINT}


def _no_data_exit(err: dict, json_output: bool) -> None:
    """Print the #153 error (JSON on stdout, or a human line) and exit 1."""
    import json as _json
    if json_output:
        print(_json.dumps(err))
    else:
        print(yellow(f"{err['message']} — probá: {err['hint']}"), file=sys.stderr)
    raise SystemExit(NO_DATA_EXIT)


def cmd_sessions(args: argparse.Namespace) -> None:
    import sqlite3 as _sqlite3
    from hub.mcp_server import EVENTS_DB, _get_sessions

    json_output = getattr(args, "json_output", False)
    err = _events_db_error(EVENTS_DB)
    if err is not None:
        _no_data_exit(err, json_output)
    try:
        data = _get_sessions(
            EVENTS_DB,
            hours=args.hours,
            provider=args.provider,
            branch=args.branch,
        )
    except _sqlite3.Error as exc:
        _no_data_exit(_read_failed(exc), json_output)

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(data, default=str))
        return

    if not data:
        label = f" on branch '{args.branch}'" if args.branch else ""
        print(yellow(f"No sessions found in the last {args.hours}h{label}."))
        return

    print(f"\n  {bold('Sessions')} (last {args.hours}h)")
    if args.branch:
        print(f"  Branch: {args.branch}")
    print(f"  {'─' * 70}")
    for s in data:
        provider = s.get("provider", "?")
        project = s.get("project", "unknown")
        title = s.get("title", "")
        branch = s.get("git_branch", "")
        model = s.get("model", "")
        events = s.get("event_count", 0)
        last = (s.get("last_event_at") or "")[:19]
        sid_short = (s.get("id") or "")[:12]

        line1 = f"    {bold(provider):>12}  {project:<30} {events:>5} events  {dim(last)}"
        print(line1)
        details = []
        if title:
            details.append(f"title={title[:50]}")
        if branch:
            details.append(f"branch={branch}")
        if model:
            details.append(f"model={model[:30]}")
        if details:
            print(f"              {dim(sid_short)}  {dim(' | '.join(details))}")
    print(f"\n  Total: {len(data)} sessions\n")


def cmd_link(args: argparse.Namespace) -> None:
    """Create an explicit link between two sessions."""
    from hub.cache.event_store import EventStore
    store = EventStore()

    source = store.get_session_detail(args.source)
    target = store.get_session_detail(args.target)

    if not source:
        print(red(f"Source session not found: {args.source}"))
        store.close()
        return
    if not target:
        print(red(f"Target session not found: {args.target}"))
        store.close()
        return

    link_type = args.type or "continues"
    created = store.link_sessions(
        source_session=source["id"],
        source_provider=source["provider"],
        target_session=target["id"],
        target_provider=target["provider"],
        link_type=link_type,
        confidence=1.0,
    )
    store.close()

    if created:
        print(green(f"Linked: {source['provider']}:{source['id'][:20]}... → {target['provider']}:{target['id'][:20]}... ({link_type})"))
    else:
        print(yellow("Link already exists."))


def cmd_chain(args: argparse.Namespace) -> None:
    """Show sessions linked to a given session."""
    import json as _json
    from hub.cache.event_store import EventStore
    store = EventStore()

    chain = store.get_session_chain(args.session_id)
    store.close()

    if not chain:
        print(yellow(f"No linked sessions found for: {args.session_id}"))
        return

    if getattr(args, "json_output", False):
        print(_json.dumps(chain, default=str))
        return

    print(f"\n  Session chain for {args.session_id[:30]}...")
    print(f"  {'─' * 60}")
    for link in chain:
        arrow = "←" if link["direction"] == "predecessor" else "→"
        title = link["title"][:40] if link["title"] else link["session_id"][:30]
        conf = f"{link['confidence']:.0%}" if link["confidence"] < 1.0 else ""
        conf_str = f" ({conf})" if conf else ""
        print(f"  {arrow} [{link['provider']:8}] {title}  {link['event_count']} events  {link['link_type']}{conf_str}")
    print()


def cmd_detect_links(args: argparse.Namespace) -> None:
    """Detect and optionally store temporal links between sessions."""
    import json as _json
    from hub.cache.event_store import EventStore
    store = EventStore()

    if args.session:
        candidates = store.detect_temporal_links(args.session, hours=args.hours)
    else:
        sessions = store.get_sessions(hours=int(args.hours))
        candidates = []
        seen: set[tuple[str, str]] = set()
        for s in sessions:
            for c in store.detect_temporal_links(s["id"], hours=args.hours):
                pair = tuple(sorted([s["id"], c["session_id"]]))
                if pair not in seen:
                    seen.add(pair)
                    c["source_session"] = s["id"]
                    c["source_provider"] = s["provider"]
                    candidates.append(c)

    if not candidates:
        print(yellow("No temporal links detected."))
        store.close()
        return

    if getattr(args, "json_output", False):
        print(_json.dumps(candidates, default=str))
        store.close()
        return

    print(f"\n  Detected {len(candidates)} potential link(s)")
    print(f"  {'─' * 60}")
    for c in candidates:
        title = c["title"][:40] if c["title"] else c["session_id"][:30]
        print(f"  [{c['provider']:8}] {title}  {c['shared_files']} shared files  {c['confidence']:.0%}")

    if args.auto:
        stored = 0
        for c in candidates:
            source = c.get("source_session", args.session)
            source_provider = c.get("source_provider", "")
            if not source_provider:
                detail = store.get_session_detail(source)
                source_provider = detail["provider"] if detail else ""
            if source_provider:
                created = store.link_sessions(
                    source_session=source,
                    source_provider=source_provider,
                    target_session=c["session_id"],
                    target_provider=c["provider"],
                    link_type="temporal",
                    confidence=c["confidence"],
                )
                if created:
                    stored += 1
        print(f"\n  Stored {stored} new link(s).")
    else:
        print(f"\n  Run with --auto to store these links.")
    print()
    store.close()


def cmd_query(args: argparse.Namespace) -> None:
    import json as _json
    import sqlite3 as _sqlite3
    from hub.mcp_server import EVENTS_DB

    if args.query_command in _QUERY_COMMANDS:
        err = _events_db_error(EVENTS_DB)
        if err is not None:
            _no_data_exit(err, True)
    try:
        _run_query(args, _json)
    except _sqlite3.Error as exc:
        _no_data_exit(_read_failed(exc), True)


_QUERY_COMMANDS = ("events", "sessions", "tokens", "tools", "search", "project",
                   "chain")


def _run_query(args: argparse.Namespace, _json) -> None:
    from hub.mcp_server import (
        EVENTS_DB,
        _get_recent_events,
        _get_active_sessions,
        _get_token_usage,
        _get_tool_stats,
        _search_events,
        _search_session_content,
        _get_project_activity,
        _get_session_chain,
    )

    match args.query_command:
        case "events":
            data = _get_recent_events(EVENTS_DB, args.limit)
        case "sessions":
            data = _get_active_sessions(EVENTS_DB, args.hours)
        case "tokens":
            data = _get_token_usage(EVENTS_DB, args.provider, args.since)
        case "tools":
            data = _get_tool_stats(EVENTS_DB, args.project, args.since, args.limit)
        case "search":
            if getattr(args, "full", False):
                data = _search_session_content(
                    EVENTS_DB, args.text,
                    provider=args.provider,
                    project=args.project,
                    limit=args.limit,
                )
            else:
                data = _search_events(
                    EVENTS_DB, args.text,
                    provider=args.provider,
                    project=args.project,
                    event_type=args.event_type,
                    limit=args.limit,
                )
        case "project":
            data = _get_project_activity(EVENTS_DB, args.name, args.since)
        case "chain":
            data = _get_session_chain(EVENTS_DB, args.session_id)
        case _:
            print("Usage: mool query {events|sessions|tokens|tools|search|project|chain}")
            return

    print(_json.dumps(data, default=str))


def cmd_workspace(args: argparse.Namespace) -> None:
    match getattr(args, "workspace_command", None):
        case "backfill":
            cmd_workspace_backfill(args)
        case "list":
            cmd_workspace_list(args)
        case "session":
            cmd_workspace_session(args)
        case "sessions":
            cmd_workspace_sessions(args)
        case "touches":
            cmd_workspace_touches(args)
        case "rollup":
            cmd_workspace_rollup(args)
        case "classify":
            cmd_workspace_classify(args)
        case "portfolio":
            cmd_workspace_portfolio(args)
        case "delivery":
            cmd_workspace_delivery(args)
        case "root":
            cmd_workspace_root(args)
        case _:
            print(
                "Usage: mool workspace {backfill|list|session|sessions|touches|"
                "rollup|classify|portfolio|delivery|root}"
            )


def cmd_workspace_backfill(args: argparse.Namespace) -> None:
    from hub.cache.event_store import DEFAULT_DB_PATH as EVENTS_DB_PATH
    from hub.cache.workspace_store import WorkspaceStore

    if not EVENTS_DB_PATH.exists():
        print(yellow(f"No events.db found at {EVENTS_DB_PATH} — nothing to attribute."))
        return

    store = WorkspaceStore()
    print(dim(f"Reading events (read-only): {EVENTS_DB_PATH}"))
    print(dim(f"Writing attributions:      {store.db_path}"))
    result = store.backfill_from_events(EVENTS_DB_PATH)
    # Fold the freshly-attributed edges into the portfolio rollup so the
    # dashboard/MCP portfolio view is populated straight after a backfill.
    rollup = store.build_rollup()
    store.detect_delivery_candidates()
    # Classify the (possibly new) workspaces for the grouped portfolio view (#24).
    # `[workspace]` ordering config (aliases + reference containers) applies in
    # the read layer — decisión 5/#64p2, decisión 4c.
    from hub.config import load_config as _load_config
    _cfg = _load_config()
    cls = store.classify_workspaces(
        EVENTS_DB_PATH,
        project_aliases=_cfg.project_aliases,
        reference_containers=_cfg.reference_containers,
    )
    store.close()

    print(green(
        f"Attributed {result['attributed']} path-touches "
        f"across {result['workspaces']} workspaces "
        f"({result['directories']} directories resolved)."
    ))
    if result["cwd_attributed"]:
        print(dim(
            f"  {result['cwd_attributed']} cwd-fallback edges for sessions "
            f"with no absolute file path (attributed by working directory)."
        ))
    if result["skipped_non_absolute"]:
        print(dim(
            f"  Skipped {result['skipped_non_absolute']} non-absolute file_path "
            f"rows (Bash command strings, not paths)."
        ))
    print(dim(
        f"  Attribution cursor set to event id {result['cursor']} "
        f"(the daemon continues incrementally from here)."
    ))
    print(dim(
        f"  Rollup: {rollup['rows']} day-rows across {rollup['workspaces']} "
        f"workspaces ({rollup['multi_source_nodes']} multi-signal)."
    ))
    print(dim(
        f"  Classified into {cls['projects']} projects; "
        f"{cls['collapsed_harness']} harness collapsed, "
        f"{cls['unclassified']} unclassified."
    ))


def cmd_workspace_rollup(args: argparse.Namespace) -> None:
    from hub.cache.event_store import DEFAULT_DB_PATH as EVENTS_DB_PATH
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    print(dim(f"Building portfolio rollup: {store.db_path}"))
    r = store.build_rollup()
    # Delivery detection reads the same real clocks — refresh it in the same pass.
    d = store.detect_delivery_candidates()
    # Refresh the #24 classification so the grouped portfolio stays in sync.
    from hub.config import load_config as _load_config
    _cfg = _load_config()
    cls = store.classify_workspaces(
        EVENTS_DB_PATH,
        project_aliases=_cfg.project_aliases,
        reference_containers=_cfg.reference_containers,
    )
    store.close()
    print(green(
        f"Rollup built: {r['rows']} day-rows across {r['workspaces']} workspaces."
    ))
    print(dim(
        f"  {r['multi_source_nodes']} workspaces lit by ≥2 signals; "
        f"git repos: {r['git_repos_matched']} matched, {r['git_repos_new']} new."
    ))
    print(dim(
        f"  Delivery candidates: {d['candidates']} "
        f"({d['quiescent_workspaces']} quiescent) — {d['by_signal']}."
    ))
    print(dim(
        f"  Classified into {cls['projects']} projects; "
        f"{cls['collapsed_harness']} harness collapsed, "
        f"{cls['unclassified']} unclassified."
    ))


def cmd_workspace_classify(args: argparse.Namespace) -> None:
    from hub.cache.event_store import DEFAULT_DB_PATH as EVENTS_DB_PATH
    from hub.cache.workspace_store import WorkspaceStore

    from hub.config import load_config

    store = WorkspaceStore()
    print(dim(f"Classifying workspaces (events.db read-only): {store.db_path}"))
    cfg = load_config()
    c = store.classify_workspaces(
        EVENTS_DB_PATH,
        project_aliases=cfg.project_aliases,
        reference_containers=cfg.reference_containers,
    )
    store.close()
    print(green(
        f"Classified {c['classified']} workspaces into {c['projects']} projects."
    ))
    print(dim(
        f"  {c['collapsed_harness']} harness folders collapsed; "
        f"{c['unclassified']} unclassified. Categories: {c['by_category']}."
    ))
    print(dim(f"  Resolved via: {c['by_resolved_via']}."))
    for w in c.get("alias_warnings", []):
        print(yellow(f"  project_aliases: {w}"))


def cmd_workspace_delivery(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    rows = store.get_delivery_candidates()
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow(
            "No delivery candidates. Run: mool workspace rollup (runs the detector)."
        ))
        return

    from hub.config import load_config, masked_label
    hide = load_config().hide_project_names

    print(f"\n  {bold('Delivery candidates')} ({len(rows)}):")
    print(dim("  candidate with confidence — never a fact; a 2nd signal is recorded"))
    print(f"  {'─' * 70}")
    for r in rows:
        label = r["remote_url"] or r["root_path"] or r["dir_path"] or r["workspace_key"]
        label = masked_label(label, hide)
        detail = r["signal_detail"] or ""
        if hide and r["signal"] == "root_artifact":
            detail = masked_label(detail, True)
        print(f"  {label}")
        print(dim(
            f"    conf {r['confidence']}  signal={r['signal']} ({detail})  "
            f"quiet since {r['quiescent_since']}"
        ))


def cmd_workspace_portfolio(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    if getattr(args, "grouped", False):
        from hub.config import load_config
        grouped = store.get_portfolio_grouped(
            getattr(args, "since", None),
            temporary_containers=load_config().temporary_containers,
        )
        store.close()
        # This CLI view keeps the flat project list (no client tier); still drop
        # the internal join-only fields (_day_set/_remote_url/_anchor_path) the
        # store now attaches for the dashboard's #29 hierarchy — they must never
        # reach output (and the two path fields would bypass masking).
        from hub.cache.portfolio_clients import strip_internal
        strip_internal(grouped)
        _print_portfolio_grouped(grouped, getattr(args, "json_output", False))
        return
    rows = store.get_portfolio(getattr(args, "since", None))
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow("Portfolio empty. Run: mool workspace rollup (after backfill)."))
        return

    from hub.config import load_config, masked_label
    hide = load_config().hide_project_names

    print(f"\n  {bold('Portfolio')} ({len(rows)} workspaces):")
    print(f"  {'─' * 70}")
    for r in rows:
        label = r["remote_url"] or r["root_path"] or r["dir_path"] or r["workspace_key"]
        label = masked_label(label, hide)
        srcs = "+".join(r["sources"]) or "—"
        meta = (
            f"[{srcs}] {r['session_touches']}s/{r['fs_touches']}f/"
            f"{r['git_touches']}g, {r['active_days']}d{_worked_suffix(r)}"
        )
        print(f"  {label}")
        print(dim(f"    {meta}  last: {r['last_activity'] or '—'}"))


def _worked_suffix(r: dict) -> str:
    """`` (Nd/Ms worked)`` from the #123 fields, appended after the rollup's
    ``Nd``; empty on the fallback basis (the number would just repeat ``Nd``)."""
    if r.get("days_worked_basis") != "edge_active_days":
        return ""
    return f" ({r.get('days_worked', 0)}d/{r.get('sessions_worked', 0)}ses worked)"


def _print_portfolio_grouped(grouped: dict, json_output: bool) -> None:
    from hub.config import load_config, masked_label
    hide = load_config().hide_project_names

    if json_output:
        import json as _json
        # Reuse the MCP masker so --json hides EVERY name field (project labels,
        # child/orphan remote_url/root_path/dir_path) exactly like the dashboard
        # and MCP surfaces — a hand-rolled pass leaked the raw paths (#24 DoD:
        # masking en toda salida nueva).
        from hub.mcp_server import _mask_grouped
        print(_json.dumps(_mask_grouped(grouped, hide), default=str))
        return

    projects = grouped.get("projects", [])
    if not projects and not grouped.get("unclassified"):
        print(yellow("Portfolio empty. Run: mool workspace classify (after rollup)."))
        return

    s = grouped.get("summary", {})
    print(f"\n  {bold('Portfolio')} — {s.get('projects', 0)} proyectos, "
          f"{s.get('collapsed_harness', 0)} carpetas de harness colapsadas, "
          f"{s.get('unclassified', 0)} sin clasificar:")
    print(f"  {'─' * 70}")
    for p in projects:
        label = masked_label(p.get("project_label") or p["project_key"], hide)
        srcs = "+".join(p["sources"]) or "—"
        extra = f"  (+{p['collapsed_harness']} harness)" if p["collapsed_harness"] else ""
        print(f"  {bold(label)}{extra}")
        print(dim(
            f"    [{srcs}] {p['session_touches']}s/{p['fs_touches']}f/"
            f"{p['git_touches']}g, {p['active_days']}d{_worked_suffix(p)}"
            f"  last: {p['last_activity'] or '—'}"
        ))
        for c in p["children"]:
            clabel = masked_label(c.get("dir_path") or c.get("root_path") or "", hide)
            print(dim(f"      └ [{c['category']}/{c['subtype']}] {clabel}"))

    orphans = grouped.get("unclassified", [])
    if orphans:
        subtype_labels = {"container": "contenedor (ruta interna)"}  # #64
        print(f"\n  {bold('Sin clasificar / herramientas')} ({len(orphans)}):")
        for o in orphans:
            olabel = masked_label(o.get("dir_path") or o.get("root_path") or "", hide)
            subtype = subtype_labels.get(o["subtype"], o["subtype"])
            print(dim(f"    · [{subtype}] {olabel}"))

    reference = grouped.get("reference", [])
    if reference:
        print(f"\n  {bold('Contenedores / referencia')} ({len(reference)}):")
        for o in reference:
            olabel = masked_label(o.get("dir_path") or o.get("root_path") or "", hide)
            print(dim(f"    · [reference] {olabel}"))

    temporary = grouped.get("temporary", [])
    if temporary:
        print(f"\n  {bold('Temporal')} ({len(temporary)}):")
        for p in temporary:
            label = masked_label(p.get("project_label") or p["project_key"], hide)
            print(dim(f"    · {label}"))


def cmd_workspace_list(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    rows = store.list_workspaces()
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow("No workspaces yet. Run: mool workspace backfill"))
        return

    from hub.config import load_config, masked_label
    hide = load_config().hide_project_names

    print(f"\n  {bold('Workspaces')} ({len(rows)}):")
    print(f"  {'─' * 70}")
    for r in rows:
        label = r["remote_url"] or r["root_path"] or r["dir_path"] or r["workspace_key"]
        label = masked_label(label, hide)
        meta = (
            f"{r['sessions']} sessions, {_files_label(r)}, "
            f"{r.get('touches', 0)} fs-touches  ·  {r['workspace_key']}"
        )
        print(f"    [{r['kind']:<10}] {label}")
        print(f"      {dim(meta)}")
    print()


def _files_label(r: dict) -> str:
    """``"N files"``, plus the cwd-fallback edges apart when present (#48)."""
    files = r.get("files", r.get("attributions", 0))
    cwd = r.get("cwd_edges") or 0
    return f"{files} files" + (f" (+{cwd} cwd)" if cwd else "")


def cmd_workspace_session(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    rows = store.get_session_workspaces(args.session_id, getattr(args, "provider", None))
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow(f"No workspaces attributed to session {args.session_id[:20]}..."))
        print(dim("  (run 'mool workspace backfill' first)"))
        return

    print(f"\n  Workspaces touched by {args.session_id[:30]}...")
    print(f"  {'─' * 60}")
    for r in rows:
        label = r["remote_url"] or r["root_path"] or r["dir_path"] or r["workspace_key"]
        print(f"    [{r['kind']:<10}] {label}  {dim(_files_label(r))}")
    print()


def cmd_workspace_sessions(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore

    store = WorkspaceStore()
    rows = store.get_workspace_sessions(args.workspace_key)
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow(f"No sessions attributed to workspace {args.workspace_key}"))
        return

    print(f"\n  Sessions that touched {args.workspace_key}")
    print(f"  {'─' * 60}")
    for r in rows:
        print(f"    [{r['provider']:<8}] {r['session_id'][:40]}  {dim(_files_label(r))}")
    print()


def cmd_workspace_touches(args: argparse.Namespace) -> None:
    from hub.cache.workspace_store import WorkspaceStore
    from hub.config import load_config, masked_label

    store = WorkspaceStore()
    rows = store.get_workspace_touches(args.workspace_key)
    store.close()

    if getattr(args, "json_output", False):
        import json as _json
        print(_json.dumps(rows, default=str))
        return

    if not rows:
        print(yellow(f"No filesystem touches for workspace {args.workspace_key}"))
        print(dim("  (mark a root: 'mool workspace root add <path>')"))
        return

    hide = load_config().hide_project_names
    print(f"\n  Filesystem touches in {args.workspace_key} ({len(rows)}):")
    print(f"  {'─' * 60}")
    for r in rows:
        path = masked_label(r["path"], hide)
        print(f"    {path}  {dim('· ' + r['source'])}")
    print()


def cmd_workspace_root(args: argparse.Namespace) -> None:
    from hub.config import (
        add_workspace_root,
        list_workspace_roots,
        remove_workspace_root,
        WORKSPACE_ROOT_DEFAULT_MAX_DEPTH,
    )

    match getattr(args, "root_command", None):
        case "add":
            depth = args.max_depth if args.max_depth is not None else WORKSPACE_ROOT_DEFAULT_MAX_DEPTH
            root = add_workspace_root(args.path, depth, args.excludes)
            print(green(f"Marked workspace root: {root.path}"))
            print(dim(f"  max_depth={root.max_depth}, extra excludes={root.excludes or '[]'}"))
            print(dim("  The watcher observes it on the next daemon start."))
        case "remove":
            if remove_workspace_root(args.path):
                print(green(f"Unmarked workspace root: {args.path}"))
            else:
                print(yellow(f"Not a marked root: {args.path}"))
        case "list":
            roots = list_workspace_roots()
            if not roots:
                print(yellow("No workspace roots marked (opt-in — nothing observed)."))
                print(dim("  Mark one: 'mool workspace root add <path>'"))
                return
            print(f"\n  {bold('Workspace roots')} ({len(roots)}):")
            print(f"  {'─' * 60}")
            for r in roots:
                print(f"    {r.path}")
                print(dim(f"      max_depth={r.max_depth}, excludes={r.excludes or '[]'}"))
            print()
        case _:
            print("Usage: mool workspace root {add|remove|list}")


def cmd_repo(args: argparse.Namespace) -> None:
    match args.repo_command:
        case "add":
            cmd_repo_add(args)
        case "list":
            cmd_repo_list(args)
        case "remove":
            cmd_repo_remove(args)
        case "sync":
            cmd_repo_sync(args)
        case "backfill-pr-stats":
            cmd_repo_backfill_pr_stats(args)
        case "backfill-issue-events":
            cmd_repo_backfill_issue_events(args)
        case _:
            print("Usage: mool repo {add|list|remove|sync|backfill-pr-stats|"
                  "backfill-issue-events}")


def cmd_repo_backfill_pr_stats(args: argparse.Namespace) -> None:
    """Backfill per-PR stats for cached PRs that have none (#80).

    Bounded by ``--limit`` (PRs per run, across repos) and resumable: it only
    asks for PRs still missing stats. A failed GraphQL batch is reported and
    the run continues; exits non-zero when any batch failed.
    """
    from pathlib import Path
    from hub.config import load_config
    from hub.cache.git_store import GitStore
    from hub.harvesters.github_harvester import fetch_pr_stats

    config = load_config()
    if args.all_registered:
        repos = [r for r in config.repos if r.github_enabled
                 and not exclusions_of(config).matches(r.owner, r.repo)]
    else:
        path = str(Path(args.path).resolve())
        repos = [r for r in config.repos if r.path == path]
        if not repos:
            print(red(f"Not registered: {path}"))
            print(dim("  Use: mool repo add /path/to/repo"))
            sys.exit(1)
        if not repos[0].github_enabled:
            print(yellow("GitHub is disabled for this repo (--no-github)."))
            return
        if _repo_excluded(config, repos[0].owner, repos[0].repo):
            sys.exit(1)
    if not repos:
        print(yellow("No GitHub-enabled repositories registered."))
        return
    if args.limit < 1:
        print(red("--limit must be >= 1"))
        sys.exit(2)
    client = _github_client_for(config, False)
    if client is None:
        sys.exit(1)

    store = GitStore()
    budget = args.limit
    total_stored = 0
    remaining = 0
    failed_repos: list[str] = []
    for r in repos:
        name = f"{r.owner}/{r.repo}"
        repo_id = store.get_repo_id(r.path)
        if repo_id is None:
            failed_repos.append(f"{name}: not in GitStore")
            continue
        missing = store.list_prs_missing_stats(repo_id)
        todo = missing[:budget]
        stored, failed = (0, 0)
        if todo:
            stored, failed = fetch_pr_stats(store, client, repo_id,
                                            r.owner, r.repo, todo)
        budget -= len(todo)
        total_stored += stored
        left = len(missing) - stored
        remaining += left
        line = f"  {name}  {green(f'{stored} PRs')}"
        if left:
            line += dim(f" ({left} pendientes)")
        if failed:
            failed_repos.append(f"{name}: {failed} batch(es) failed")
            line += f" {red(f'{failed} batch(es) failed')}"
        print(line)
        if budget <= 0:
            break
    store.close()
    print(green(f"\nPR stats: {total_stored} PRs stored."))
    if remaining or budget <= 0:
        print(dim("  Rerun to continue — only PRs still missing stats are fetched."))
    if failed_repos:
        for e in failed_repos:
            print(red(f"    - {e}"))
        sys.exit(1)


def cmd_repo_backfill_issue_events(args: argparse.Namespace) -> None:
    """Backfill timeline events for cached issues/PRs never read yet (E19).

    Bounded by ``--limit`` (elements per run, across repos) and resumable:
    only elements without a timeline sync marker are asked. Idempotent: the
    store ignores events already present. Before marking elements ``gone`` it
    checks the repo: an inaccessible repo (403/404) leaves everything pending,
    is reported once and does not fail the run. Exits non-zero when an element
    or a repo access check fails.
    """
    from pathlib import Path
    from hub.config import load_config
    from hub.cache.git_store import GitStore
    from hub.harvesters.github_harvester import (
        fetch_issue_events, repo_access_status,
    )

    config = load_config()
    if args.all_registered:
        repos = [r for r in config.repos if r.github_enabled
                 and not exclusions_of(config).matches(r.owner, r.repo)]
    else:
        path = str(Path(args.path).resolve())
        repos = [r for r in config.repos if r.path == path]
        if not repos:
            print(red(f"Not registered: {path}"))
            print(dim("  Use: mool repo add /path/to/repo"))
            sys.exit(1)
        if not repos[0].github_enabled:
            print(yellow("GitHub is disabled for this repo (--no-github)."))
            return
        if _repo_excluded(config, repos[0].owner, repos[0].repo):
            sys.exit(1)
    if not repos:
        print(yellow("No GitHub-enabled repositories registered."))
        return
    if args.limit < 1:
        print(red("--limit must be >= 1"))
        sys.exit(2)
    pause = float(getattr(args, "pause", 0.0) or 0.0)
    if pause < 0:
        print(red("--pause must be >= 0"))
        sys.exit(2)
    all_mode = bool(getattr(args, "all_items", False))
    client = _github_client_for(config, False)
    if client is None:
        sys.exit(1)

    import time
    store = GitStore()
    budget = args.limit
    total_synced = 0
    remaining = 0
    fetched_any = False
    failed_repos: list[str] = []
    for r in repos:
        name = f"{r.owner}/{r.repo}"
        repo_id = store.get_repo_id(r.path)
        if repo_id is None:
            failed_repos.append(f"{name}: not in GitStore")
            continue
        access = None
        retryable = store.list_issue_events_gone(repo_id, retryable_only=True)
        missing = (store.list_all_issue_numbers(repo_id) if all_mode
                   else store.list_issues_missing_events(repo_id))
        if missing or retryable:
            access = repo_access_status(client, r.owner, r.repo)
            if access in (403, 404):
                pending = len(missing) + len(retryable)
                line = f"  {name}  {yellow(f'repo not accessible (HTTP {access})')}"
                if pending:
                    line += dim(f" ({pending} pending)")
                print(line)
                _log_cli("Repo %s: HTTP %s — no access to the repo; nothing "
                         "is marked gone, %d element(s) stay pending",
                         name, access, pending)
                remaining += pending
                continue
            if access is not None and access not in (200, 304):
                failed_repos.append(
                    f"{name}: repo access check failed (HTTP {access})")
                print(f"  {name}  {red(f'repo check failed (HTTP {access})')}")
                _log_cli("Repo %s: access check failed (HTTP %s); elements "
                         "stay pending", name, access)
                remaining += len(missing) + len(retryable)
                continue
            if retryable and (access is None or access in (200, 304)):
                store.reset_issue_events_gone(repo_id)
                missing = (store.list_all_issue_numbers(repo_id) if all_mode
                           else store.list_issues_missing_events(repo_id))
        todo = missing[:budget]
        synced = failed = 0
        if todo:
            if pause > 0 and fetched_any:
                time.sleep(pause)
            synced, failed = fetch_issue_events(
                store, client, repo_id, r.owner, r.repo, todo,
                max_pages=None,
                repo_accessible=True if access in (200, 304) else None,
                pause=pause)
            fetched_any = True
        budget -= len(todo)
        total_synced += synced
        left = len(store.list_issues_missing_events(repo_id))
        if not all_mode:
            remaining += left
        line = f"  {name}  {green(f'{synced} elements')}"
        if left and not all_mode:
            line += dim(f" ({left} pendientes)")
        if failed:
            failed_repos.append(f"{name}: {failed} element(s) failed")
            line += f" {red(f'{failed} failed')}"
        print(line)
        if budget <= 0:
            break
    store.close()
    print(green(f"\nIssue timeline: {total_synced} elements stored."))
    if all_mode:
        if budget <= 0:
            print(dim("  Rerun to continue — --all rotates from the least "
                      "recently read elements."))
    elif remaining or budget <= 0:
        print(dim("  Rerun to continue — only elements without a timeline "
                  "sync are fetched."))
    if failed_repos:
        for e in failed_repos:
            print(red(f"    - {e}"))
        sys.exit(1)


def _github_client_for(config, no_github: bool):
    """GitHubClient del token configurado, o None (sin token / --no-github).

    Imprime el aviso una vez. El backfill completo de issues/PRs es best-effort:
    sin token, el flag de historia queda sin marcar (la UI rotula "desde").
    """
    if no_github:
        return None
    from hub.config import get_github_token, get_github_tokens
    token = get_github_token(config)
    owner_tokens = get_github_tokens(config)
    if not token and not owner_tokens:
        print(yellow("No GitHub token (config / GITHUB_TOKEN / gh auth) — "
                     "skipping the issues/PRs history backfill."))
        return None
    from hub.integrations.github_client import GitHubClient
    return GitHubClient(
        token, owner_tokens=owner_tokens,
        min_remaining=getattr(config, "github_min_remaining", 0))


def _full_history_ingest(
    store, repo_id: int, repo_config, harvester, client,
) -> dict:
    """Ingesta de historial COMPLETO de un repo (#59): git + issues/PRs.

    ``--all`` es la promesa "all-time de verdad": además del git sin acotar,
    completa la historia de issues/PRs (el poll incremental corta a 1000
    items). El flag ``history_complete`` se marca SÓLO si TODAS las capas
    aplicables corrieron: git OK y, si el repo es github-enabled, el backfill
    de GitHub OK. Un repo local (``github_enabled=False``) se completa con git.
    Devuelve ``{"ok", "commits", "items", "complete", "reason"}``; con
    ``reason == "github"`` suma ``http_status`` (0 = red/excepción, #69).
    """
    from hub.harvesters.git_harvester import GIT_READ_FAILED

    from hub.config import repo_has_git
    if not repo_has_git(repo_config):
        count = 0  # board (#93) / remote-only (#94): no git history to read
    else:
        count = harvester.ingest_history(repo_config.path, days=None)
    if count == GIT_READ_FAILED:
        return {"ok": False, "commits": 0, "items": 0, "complete": False,
                "reason": "git"}
    items = 0
    complete = True
    if getattr(repo_config, "github_enabled", False):
        if client is None:
            complete = False
        else:
            items, status = _sync_github_issues(store, repo_id, repo_config, client)
            if items < 0:
                return {"ok": True, "commits": count, "items": 0,
                        "complete": False, "reason": "github",
                        "http_status": status}
    if complete:
        store.mark_history_complete(repo_id)
    return {"ok": True, "commits": count, "items": items,
            "complete": complete, "reason": None}


def cmd_repo_add(args: argparse.Namespace) -> None:
    from pathlib import Path
    from hub.config import add_repo, save_config, load_config
    from hub.cache.git_store import GitStore
    from hub.harvesters.git_harvester import GitHarvester

    if getattr(args, "owner", None):
        _repo_add_owner(args)
        return
    if getattr(args, "remote", False):
        _repo_add_remote(args)
        return
    board = getattr(args, "board", False)
    if board and not Path(args.path).exists():
        from hub.config import board_repo_config
        if args.no_github:
            print(red("Error: a board repo is read only through GitHub; "
                      "--no-github leaves nothing to sync"))
            return
        try:
            repo_config = board_repo_config(args.path)
        except ValueError as e:
            print(red(f"Error: {e}"))
            return
        path = repo_config.path
    else:
        path = str(Path(args.path).resolve())
        try:
            repo_config = add_repo(path, no_github=args.no_github)
        except ValueError as e:
            print(red(f"Error: {e}"))
            return
        if board:
            repo_config.kind = "board"

    config = load_config()
    if _repo_excluded(config, repo_config.owner, repo_config.repo):
        return
    if any(r.path == path for r in config.repos):
        print(yellow(f"Already registered: {repo_config.owner}/{repo_config.repo}"))
        return

    config.repos.append(repo_config)
    save_config(config)

    store = GitStore()
    store.register_repo(repo_config)
    repo_id = store.get_repo_id(repo_config.path)

    harvester = GitHarvester(store)

    if repo_config.kind == "board":
        # Issues-only backlog (#93): no git. The daemon's issues sync fills
        # the backlog; --all backfills every issue now.
        items_note = ""
        if args.all_history:
            client = _github_client_for(config, args.no_github)
            if client is not None:
                items, status = _sync_github_issues(store, repo_id, repo_config, client)
                items_note = (f"  Synced {items} issues" if items >= 0
                              else f"  {_github_failure(status)}")
        store.close()
        print(green(f"Registered board {repo_config.owner}/{repo_config.repo}"))
        print(dim("  kind = board: no git; the daemon syncs its issues"))
        if items_note:
            print(items_note)
        return

    if args.all_history:
        print(dim("Ingesting full history — this may take several minutes..."))
        client = _github_client_for(config, args.no_github)
        res = _full_history_ingest(store, repo_id, repo_config, harvester, client)
        store.close()
        print(green(f"Registered {repo_config.owner}/{repo_config.repo}"))
        if not res["ok"]:
            # count < 0 (GIT_READ_FAILED): el repo quedó registrado (el add tuvo
            # éxito) pero el backfill falló. Aviso sin exit no-cero (#34).
            print(yellow(f"  Could not read git history in {path} (see logs) — "
                         f"run 'mool repo sync {path}' to retry"))
            return
        gh_note = f", {res['items']} issues/PRs" if res["items"] else ""
        complete = "historia completa" if res["complete"] else "historia parcial"
        print(f"  Ingested {res['commits']} commits{gh_note} (full history, {complete})")
        if res["reason"] == "github":
            # Same wording as --all-registered (#69); the add itself succeeded and
            # the exit code stays 0 — the repo is left in partial history.
            print(yellow(f"  {_github_failure(res.get('http_status'))}"))
        return

    count = harvester.ingest_history(path, days=args.days)
    store.close()
    print(green(f"Registered {repo_config.owner}/{repo_config.repo}"))
    # count < 0 (GIT_READ_FAILED): el repo quedó registrado (el add tuvo éxito)
    # pero el backfill del historial falló. Avisamos sin exit no-cero — el add
    # sí funcionó — y no lo reportamos como "0 commits" (#34). El retry se hace
    # con `mool repo sync`, que sí devuelve exit no-cero ante el fallo.
    if count < 0:
        print(yellow(f"  Could not read git history in {path} (see logs) — "
                     f"run 'mool repo sync {path}' to retry"))
    else:
        print(f"  Ingested {count} commits (last {args.days} days)")


_EXCLUDED_MSG = ("{name} está excluido (exclude_owners/exclude_repos): "
                 "MoolMesh nunca lo lee")


def _repo_excluded(config, owner: str, repo: str) -> bool:
    """Print and return True when ``owner/repo`` is excluded (#95)."""
    if exclusions_of(config).matches(owner, repo):
        print(red("Error: " + _EXCLUDED_MSG.format(name=f"{owner}/{repo}")))
        return True
    return False


def _resolve_repo_arg(spec: str) -> str:
    """The registered key ``spec`` names: a filesystem path, or ``owner/repo``
    of a clone-less repo (board #93 / remote #94), matched case-insensitively
    against the config so a repo renamed since (#94) is still found by its
    current name."""
    from pathlib import Path
    from hub.config import (BOARD_PATH_PREFIX, find_repo_by_slug, load_config,
                            parse_board_slug)
    path = str(Path(spec).resolve())
    if Path(spec).exists():
        return path
    if spec.startswith(("board:", "remote:")):
        return spec
    found = find_repo_by_slug(load_config().repos, spec)
    if found is not None:
        return found.path
    parsed = parse_board_slug(spec)
    if parsed:  # legacy board key shape (#93)
        return f"{BOARD_PATH_PREFIX}github.com/{parsed[0]}/{parsed[1]}"
    return path


def _register_remote_repo(store, client, owner: str, repo: str,
                          github_id: int | None = None) -> tuple[str, str]:
    """Register ``owner/repo`` as a remote-only code repo (#94).

    Identity is the numeric GitHub id: when it is known (``github_id``, or
    one ``GET /repos/{owner}/{repo}`` with a client) and a registered repo
    already holds it, that repo was transferred or renamed — its row and
    config entry are updated instead of creating another one. Returns
    ``(outcome, name)``: ``added`` | ``exists`` | ``renamed`` | ``error``.
    """
    from hub.config import (find_repo_by_slug, keyed_repo_path, load_config,
                            remote_repo_config, rename_repo_in_config,
                            repo_has_git, save_config)

    name = f"{owner}/{repo}"
    if exclusions_of(load_config()).matches(owner, repo):
        return "error", _EXCLUDED_MSG.format(name=name)
    if github_id is None and client is not None:
        try:
            status, data, _ = client.get_repo(owner, repo)
        except Exception:
            status, data = 0, None
        if status == 200 and data:
            try:
                github_id = int(data["id"])
                owner, repo = str(data["full_name"]).split("/", 1)
                name = f"{owner}/{repo}"
            except (KeyError, TypeError, ValueError):
                github_id = None
        elif status in (401, 403, 404):
            return "error", f"{name}: {_github_failure(status).split(' (')[0]}"

    config = load_config()
    if exclusions_of(config).matches(owner, repo):  # the API named an excluded repo
        return "error", _EXCLUDED_MSG.format(name=name)
    if github_id is not None:
        known = store.get_repo_by_github_id(github_id)
        if known is not None:
            if (known["owner"].lower(), known["repo_name"].lower()) == (
                    owner.lower(), repo.lower()):
                return "exists", name
            # Same GitHub repo under a new owner/name: keep its history.
            cfg = next((r for r in config.repos if r.path == known["path"]),
                       None)
            new_key = None
            if cfg is not None and not repo_has_git(cfg):
                new_key = keyed_repo_path(cfg.kind, owner, repo)
            store.set_github_identity(known["id"], github_id, owner, repo,
                                      path=new_key)
            if cfg is not None:
                rename_repo_in_config(cfg.path, owner, repo)
            return "renamed", f"{known['owner']}/{known['repo_name']} → {name}"
    if find_repo_by_slug(config.repos, name) is not None or any(
            (r.owner.lower(), r.repo.lower()) == (owner.lower(), repo.lower())
            for r in config.repos):
        return "exists", name
    repo_config = remote_repo_config(name)
    config.repos.append(repo_config)
    save_config(config)
    repo_id = store.register_repo(repo_config)
    if github_id is not None:
        store.set_github_identity(repo_id, github_id, owner, repo)
    return "added", name


def _repo_add_remote(args: argparse.Namespace) -> None:
    """``mool repo add --remote OWNER/REPO`` (#94)."""
    from hub.config import load_config, parse_board_slug
    from hub.cache.git_store import GitStore

    if args.no_github:
        print(red("Error: a remote repo is read only through GitHub; "
                  "--no-github leaves nothing to sync"))
        return
    parsed = parse_board_slug(args.path)
    if parsed is None:
        print(red(f"Error: expected owner/repo: {args.path}"))
        return
    config = load_config()
    if _repo_excluded(config, *parsed):
        return
    client = _github_client_for(config, False)
    store = GitStore()
    try:
        outcome, name = _register_remote_repo(store, client, *parsed)
        if outcome == "error":
            print(red(f"Error: {name}"))
            return
        if outcome == "exists":
            print(yellow(f"Already registered: {name}"))
            return
        if outcome == "renamed":
            print(green(f"Renamed: {name} (same GitHub repo — history kept)"))
            return
        print(green(f"Registered remote {name}"))
        print(dim("  kind = remote: no clone; the daemon syncs its issues, "
                  "PRs and PR stats"))
        if args.all_history and client is not None:
            repo_cfg = next(r for r in load_config().repos
                            if r.kind == "remote" and f"{r.owner}/{r.repo}" == name)
            repo_id = store.get_repo_id(repo_cfg.path)
            res = _full_history_ingest(store, repo_id, repo_cfg, None, client)
            if res["reason"] == "github":
                print(yellow(f"  {_github_failure(res.get('http_status'))}"))
            else:
                print(f"  Synced {res['items']} issues/PRs (full history)")
    finally:
        store.close()


def _repo_add_owner(args: argparse.Namespace) -> None:
    """``mool repo add --owner OWNER [--include PAT ...] [--dry-run]`` (#94).

    Lists the repos of an organization or a personal account (paginated,
    capped by ``--limit``, stops early on a low rate budget) and registers
    each as remote-only — by its numeric GitHub id, so one already
    registered under an older name is renamed, not duplicated.
    """
    import fnmatch
    from hub.config import load_config
    from hub.cache.git_store import GitStore

    owner = args.owner.strip().strip("/")
    if not owner or "/" in owner:
        print(red(f"Error: expected an owner (organization or user): {owner}"))
        sys.exit(2)
    if args.limit < 1:
        print(red("--limit must be >= 1"))
        sys.exit(2)
    config = load_config()
    if owner.lower() in exclusions_of(config).owners:
        # Confidential owner (#95): not even listed — no API call.
        print(red("Error: " + _EXCLUDED_MSG.format(name=owner)))
        sys.exit(1)
    client = _github_client_for(config, False)
    if client is None:
        print(red("Error: --owner lists repos through the GitHub API and "
                  "needs a token"))
        sys.exit(1)
    status, listed, truncated = client.list_owner_repos(owner,
                                                        max_repos=args.limit)
    if status != 200:
        print(red(f"Error listing {owner}: "
                  f"{_github_failure(status).split(' (')[0]}"))
        sys.exit(1)
    pats = [p.lower() for p in (args.include or [])]
    chosen = []
    skipped = 0
    for item in listed:
        try:
            gid = int(item["id"])
            o, n = str(item["full_name"]).split("/", 1)
        except (KeyError, TypeError, ValueError):
            continue
        if exclusions_of(config).matches(o, n):
            skipped += 1  # confidential (#95): never registered
            continue
        if pats and not any(fnmatch.fnmatchcase(n.lower(), p) for p in pats):
            continue
        chosen.append((o, n, gid, bool(item.get("archived"))))
    print(f"\n  {bold(owner)}: {len(chosen)} repo(s)"
          + (f" matching {', '.join(args.include)}" if pats else "")
          + (dim(f" (listing stopped at {len(listed)} — raise --limit)")
             if truncated else "")
          + (dim(f" ({skipped} excluded)") if skipped else ""))
    if args.dry_run:
        for o, n, _gid, archived in chosen:
            print(f"    {o}/{n}" + (dim("  archived") if archived else ""))
        print(dim("  --dry-run: nothing registered"))
        return
    store = GitStore()
    counts = {"added": 0, "exists": 0, "renamed": 0, "error": 0}
    try:
        for o, n, gid, _archived in chosen:
            outcome, name = _register_remote_repo(store, None, o, n,
                                                  github_id=gid)
            counts[outcome] += 1
            mark = {"added": green("+"), "exists": dim("="),
                    "renamed": yellow("→"), "error": red("✗")}[outcome]
            print(f"    {mark} {name}")
    finally:
        store.close()
    print(green(f"  {counts['added']} registered") + dim(
        f", {counts['exists']} already registered, "
        f"{counts['renamed']} renamed"))


def cmd_repo_list(args: argparse.Namespace) -> None:
    from hub.config import load_config
    from hub.cache.git_store import GitStore

    config = load_config()
    if not config.repos:
        print(yellow("No repositories registered."))
        print(dim("  Use: mool repo add /path/to/repo"))
        return

    store = GitStore()
    print(f"\n  {bold('Registered repositories')} ({len(config.repos)}):")
    print(f"  {'─' * 60}")
    for r in config.repos:
        repo_id = store.get_repo_id(r.path)
        commits = store.count_commits(repo_id) if repo_id else 0
        github = green("✓ GitHub") if r.github_enabled else dim("  local")
        if r.kind == "board":
            print(f"    {r.owner}/{r.repo:<25} {'board':>13}  {github}")
        elif r.kind == "remote":
            print(f"    {r.owner}/{r.repo:<25} {'no clone':>13}  {github}")
        else:
            print(f"    {r.owner}/{r.repo:<25} {commits:>5} commits  {github}")
        print(f"      {dim(r.path)}")
    store.close()
    print()


def cmd_repo_remove(args: argparse.Namespace) -> None:
    from pathlib import Path
    from hub.config import remove_repo
    from hub.cache.git_store import GitStore

    path = _resolve_repo_arg(args.path)

    found = remove_repo(path)

    if not found:
        print(red(f"Not found: {path}"))
        return

    store = GitStore()
    store.remove_repo(path)
    store.close()

    print(green(f"Removed: {path}"))


def cmd_repo_sync(args: argparse.Namespace) -> None:
    from pathlib import Path

    if getattr(args, "all_registered", False):
        _sync_all_registered(args)
        return

    from hub.config import load_config
    from hub.cache.git_store import GitStore
    from hub.harvesters.git_harvester import GitHarvester

    path = _resolve_repo_arg(args.path)
    config = load_config()

    repo_cfg = next((r for r in config.repos if r.path == path), None)
    if repo_cfg is None:
        print(red(f"Not registered: {path}"))
        print(dim("  Use: mool repo add /path/to/repo"))
        return
    if _repo_excluded(config, repo_cfg.owner, repo_cfg.repo):
        sys.exit(1)

    store = GitStore()
    repo_id = store.get_repo_id(path)
    if repo_id is None:
        print(red(f"Not found in GitStore: {path}"))
        store.close()
        return

    harvester = GitHarvester(store)
    days = None if args.all_history else args.days

    if repo_cfg.kind in ("board", "remote") and not args.all_history:
        store.close()
        print(dim(f"kind = {repo_cfg.kind}: no git history to sync "
                  "(use --all to backfill its issues/PRs)"))
        return

    if args.all_history:
        print(dim("Ingesting full history — this may take several minutes..."))
        client = _github_client_for(config, getattr(args, "no_github", False))
        res = _full_history_ingest(store, repo_id, repo_cfg, harvester, client)
        store.close()
        if not res["ok"]:
            print(red(f"Error reading git in {path} (see logs)"))
            sys.exit(1)
        gh_note = f", {res['items']} issues/PRs" if res["items"] else ""
        complete = "historia completa" if res["complete"] else "historia parcial"
        print(green(f"Synced: {res['commits']} new commits{gh_note} "
                    f"(full history, {complete})"))
        if res["reason"] == "github":
            # Same wording as --all-registered (#69); the exit code stays 0 as
            # before — the repo is left in partial history and a rerun resumes.
            print(yellow(f"  {_github_failure(res.get('http_status'))}"))
        return

    count = harvester.ingest_history(path, days=days)
    store.close()

    # count < 0 (GIT_READ_FAILED): git falló leyendo el historial — no es "0
    # commits". Reportamos error real + exit no-cero en vez de mentir (#34).
    if count < 0:
        print(red(f"Error reading git in {path} (see logs)"))
        sys.exit(1)

    print(green(f"Synced: {count} new commits ingested (last {days} days)"))


def _sync_github_issues(
    store, repo_id: int, repo_config, client,
) -> tuple[int, int]:
    """Full issues+PRs backfill for one repo (#59). Returns ``(items, status)``.

    On error ``items`` is -1 and ``status`` the HTTP status that failed it (404,
    403…), or 0 for a network error / exception (#69); on success it is 200.

    The incremental harvester caps at ``max_pages=10`` (1000 items, sorted by
    ``updated`` desc) — enough for polling, not for history: a busy repo
    silently loses its older issues/PRs. ``repo sync --all`` therefore pulls
    every page (``max_pages=None``) and upserts idempotently.
    """
    try:
        status, data, _ = client.list_issues(
            repo_config.owner, repo_config.repo, state="all", max_pages=None)
    except Exception:
        _log_cli("GitHub backfill failed for %s/%s",
                 repo_config.owner, repo_config.repo, exc_info=True)
        return -1, 0
    if status != 200 or data is None:
        _log_cli("GitHub backfill for %s/%s returned HTTP %s",
                 repo_config.owner, repo_config.repo, status)
        return -1, status
    # Reuse the harvester's shaping so the row contract stays in one place.
    from hub.harvesters.github_harvester import (
        fetch_issue_hierarchy, shape_issues, store_comment_references,
        store_issue_references,
    )
    from hub.cache.git_store import _to_local_naive
    issues = shape_issues(data)
    store.upsert_issues(repo_id, issues)
    store.mark_github_sync(repo_id)
    # E19 change 2: references from the full payload (before the 500-char
    # body truncation), plus parent/sub-issues via the API. Best effort: the
    # issues themselves are already stored. Gated by [github] references
    # (default false): off, the backfill requests nothing extra and writes no
    # references/hierarchy/comments.
    try:
        from hub.config import load_config
        cfg = load_config()
        patterns = list(getattr(cfg, "reference_patterns", []) or [])
        refs_enabled = bool(getattr(cfg, "github_references", False))
    except Exception:
        patterns = []
        refs_enabled = False
    if refs_enabled:
        try:
            store_issue_references(store, repo_id, repo_config.owner,
                                   repo_config.repo, data, patterns)
        except Exception:
            _log_cli("References backfill failed for %s/%s",
                     repo_config.owner, repo_config.repo, exc_info=True)
        try:
            issue_numbers = [int(item["number"]) for item in data
                             if "pull_request" not in item]
            hierarchy_updated = {
                int(item["number"]): _to_local_naive(item.get("updated_at") or "")
                for item in data if "pull_request" not in item
            }
            fetch_issue_hierarchy(store, client, repo_id, repo_config.owner,
                                  repo_config.repo, issue_numbers,
                                  synced_updated_at=hierarchy_updated)
        except Exception:
            _log_cli("Issue hierarchy backfill failed for %s/%s",
                     repo_config.owner, repo_config.repo, exc_info=True)
        try:
            result = client.list_issue_comments(repo_config.owner,
                                                repo_config.repo, max_pages=None)
            if (isinstance(result, tuple) and len(result) == 3
                    and result[0] == 200 and isinstance(result[1], list)):
                store_comment_references(store, repo_id, repo_config.owner,
                                         repo_config.repo, result[1], patterns)
        except Exception:
            _log_cli("Comment references backfill failed for %s/%s",
                     repo_config.owner, repo_config.repo, exc_info=True)
    return len(issues), 200


def _github_failure(status: int | None) -> str:
    """One-line reason for a failed issues/PRs backfill (#69).

    By the time it fails, the repo's local git history was already ingested.
    """
    if status == 404:
        why = "GitHub 404 — repo not found or not visible to the token"
    elif status == 401:
        why = "GitHub 401 — token invalid or expired"
    elif status in (403, 429):
        why = f"GitHub {status} — token lacks access or rate limit reached"
    elif status and status >= 400:
        why = f"GitHub history failed (HTTP {status})"
    elif status == 0:
        why = "GitHub history failed (no response from GitHub)"
    else:
        why = "GitHub history failed"
    return f"{why} (local git history was ingested)"


def _sync_all_registered(args: argparse.Namespace) -> None:
    """Sync every registered repo in one bounded, resumable pass (#59).

    Per-repo independent: an error (git read failure, GitHub backfill failure,
    missing store row) is recorded and the loop continues. With ``--all``, both
    layers go to full history — git without bounds and github-enabled repos'
    issues/PRs past the poller's 1000-item cap; ``history_complete`` is marked
    only when every applicable layer succeeded. Rerunning is safe — commits
    dedupe by sha, issues upsert. Exits non-zero when any repo failed.
    """
    from hub.config import load_config
    from hub.cache.git_store import GitStore
    from hub.harvesters.git_harvester import GitHarvester, GIT_READ_FAILED

    config = load_config()
    if not config.repos:
        print(yellow("No repositories registered."))
        print(dim("  Use: mool repo add /path/to/repo"))
        return

    days = None if args.all_history else args.days
    days_desc = "full history" if days is None else f"last {days} days"
    total = len(config.repos)
    store = GitStore()
    harvester = GitHarvester(store)

    client = None
    github_skipped = False
    if args.all_history:
        client = _github_client_for(config, getattr(args, "no_github", False))
        github_skipped = client is None and not getattr(args, "no_github", False)

    new_commits = 0
    new_items = 0
    partial = 0
    errors: list[str] = []
    for i, r in enumerate(config.repos, 1):
        name = f"{r.owner}/{r.repo}"
        if exclusions_of(config).matches(r.owner, r.repo):
            print(f"  [{i}/{total}] {name}  {dim('excluded (skipped)')}")
            continue
        repo_id = store.get_repo_id(r.path)
        if repo_id is None:
            errors.append(f"{name}: not in GitStore")
            print(f"  [{i}/{total}] {name}  {red('error')} (not in GitStore)")
            continue

        if days is None:
            res = _full_history_ingest(store, repo_id, r, harvester, client)
            if not res["ok"]:
                errors.append(f"{name}: git read failed")
                print(f"  [{i}/{total}] {name}  {red('error')} (git read failed)")
                continue
            if res["reason"] == "github":
                errors.append(f"{name}: {_github_failure(res.get('http_status'))}")
            new_commits += res["commits"]
            new_items += res["items"]
            extra = f", {res['items']} issues/PRs" if res["items"] else ""
            if not res["complete"]:
                partial += 1
                extra += dim(" (historia parcial)")
            print(f"  [{i}/{total}] {name}  "
                  f"{green(f'{res['commits']} new commits')}{extra} (full history)")
            continue

        if r.kind in ("board", "remote"):
            print(f"  [{i}/{total}] {name}  {dim(f'{r.kind} (no git)')}")
            continue
        count = harvester.ingest_history(r.path, days=days)
        if count == GIT_READ_FAILED:
            errors.append(f"{name}: git read failed")
            print(f"  [{i}/{total}] {name}  {red('error')} (git read failed)")
            continue
        new_commits += count
        print(f"  [{i}/{total}] {name}  {green(f'{count} new commits')} ({days_desc})")

    store.close()
    print(green(f"\nSynced {total - len(errors)}/{total} repos: "
                f"{new_commits} new commits"
                + (f", {new_items} issues/PRs" if new_items else "")
                + f" ({days_desc})."))
    if github_skipped:
        print(dim("  GitHub history: skipped (no token)."))
    if partial:
        print(dim(f"  {partial} repo(s) con historia parcial — la UI rotula "
                  f"'desde <fecha>' hasta completarlas."))
    if errors:
        print(red(f"  {len(errors)} error(s):"))
        for e in errors:
            print(red(f"    - {e}"))
        print(dim("  Rerun to resume — per-repo, idempotent."))
        sys.exit(1)


def _log_cli(msg: str, *a, **kw) -> None:
    """Log de un helper CLI (contexto sin nombres en stdout)."""
    from hub.log import get as _get
    _get("CLI").warning(msg, *a, **kw)


if __name__ == "__main__":
    main()
