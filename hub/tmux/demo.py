"""Disposable local tmux demo session with fake scripts (no real agents)."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

DEMO_SESSION = "mool-demo"

WORK_SCRIPT = r"""#!/usr/bin/env bash
spinner=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏)
i=0
while true; do
  printf '\r%s Trabajando (iteración %s) · esc to interrupt   ' "${spinner[$((i % ${#spinner[@]}))]}" "$i"
  i=$((i + 1))
  sleep 1
done
"""

ASK_SCRIPT = r"""#!/usr/bin/env bash
printf 'Do you want to proceed? (y/n)\n'
printf '❯ 1. Yes\n'
printf '  2. No\n'
exec sleep 86400
"""

DONE_SCRIPT = r"""#!/usr/bin/env bash
spinner=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏)
i=1
while [ "$i" -le 20 ]; do
  printf '\r%s Trabajando (iteración %s/20) · esc to interrupt   ' "${spinner[$((i % ${#spinner[@]}))]}" "$i"
  sleep 1
  i=$((i + 1))
done
printf '\r                                                        \r'
printf 'Tarea terminada.\n'
printf '❯ '
exec sleep 86400
"""

BUILD_SCRIPT = r"""#!/usr/bin/env bash
printf 'Compilando…\n'
sleep 2
printf 'Error: build failed (exit 1)\n'
printf 'FAILED\n'
exec bash --norc --noprofile
"""

SERVE_SCRIPT = r"""#!/usr/bin/env bash
i=1
while true; do
  printf 'serve: request %s ok\n' "$i"
  i=$((i + 1))
  sleep 2
done
"""

SCRIPT_FILES = {
    "fake-agent-work.sh": WORK_SCRIPT,
    "fake-agent-ask.sh": ASK_SCRIPT,
    "fake-agent-done.sh": DONE_SCRIPT,
    "fake-build.sh": BUILD_SCRIPT,
    "fake-serve.sh": SERVE_SCRIPT,
}


class DemoError(RuntimeError):
    """User-facing failure of the tmux demo command."""


def demo_instructions() -> str:
    return "\n".join([
        f"Demo tmux lista: sesión '{DEMO_SESSION}' con ventanas "
        "agentes, build y sistema.",
        "Para verla:",
        "  mool tmux serve   (y abrí /tmux en http://127.0.0.1:5201)",
        f"  o tmux attach -t {DEMO_SESSION}",
        f"Para borrarla: mool tmux demo --stop",
    ])


def monitor_command(which=None) -> str:
    which = which or shutil.which
    return "htop" if which("htop") else "top"


def _new_script_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    parent = None
    if base:
        candidate = Path(base).expanduser()
        if candidate.is_dir() and os.access(candidate, os.W_OK | os.X_OK):
            parent = str(candidate)
    return Path(tempfile.mkdtemp(prefix="mool-demo-", dir=parent))


def write_scripts(directory: Path) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for name, body in SCRIPT_FILES.items():
        path = directory / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        paths[name] = path
    return paths


def _run_tmux(runner, args: list[str], timeout: float = 10):
    try:
        return runner(args, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise DemoError(
            "tmux no está instalado; instalalo para usar la demo") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DemoError(f"no se pudo ejecutar tmux: {exc}") from exc


def _kill_quietly(runner) -> None:
    try:
        runner(["tmux", "kill-session", "-t", DEMO_SESSION],
               capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def create_demo(runner=subprocess.run, which=None) -> Path:
    """Create the ``mool-demo`` session with fake panes; raise if it exists."""
    which = which or shutil.which
    result = _run_tmux(runner, ["tmux", "has-session", "-t", DEMO_SESSION])
    if result.returncode == 0:
        raise DemoError(
            f"la sesión tmux '{DEMO_SESSION}' ya existe; no la piso. "
            f"Usá `mool tmux demo --stop` o `tmux attach -t {DEMO_SESSION}`.")
    script_dir = _new_script_dir()
    scripts = write_scripts(script_dir)
    monitor = monitor_command(which)
    d = str(script_dir)
    # (tmux command, fallback target, what to start in the new pane or None).
    # ``-P -F #{pane_id}`` prints the new pane's id, so the targets do not
    # depend on the user's base-index / pane-base-index settings.
    plan = [
        (["new-session", "-d", "-s", DEMO_SESSION, "-n", "agentes", "-c", d],
         f"{DEMO_SESSION}:agentes.0", scripts["fake-agent-work.sh"]),
        (["split-window", "-t", f"{DEMO_SESSION}:agentes", "-c", d],
         f"{DEMO_SESSION}:agentes.1", scripts["fake-agent-ask.sh"]),
        (["split-window", "-t", f"{DEMO_SESSION}:agentes", "-c", d],
         f"{DEMO_SESSION}:agentes.2", scripts["fake-agent-done.sh"]),
        (["new-window", "-t", DEMO_SESSION, "-n", "build", "-c", d],
         f"{DEMO_SESSION}:build.0", scripts["fake-build.sh"]),
        (["split-window", "-t", f"{DEMO_SESSION}:build", "-c", d],
         f"{DEMO_SESSION}:build.1", None),
        (["new-window", "-t", DEMO_SESSION, "-n", "sistema", "-c", d],
         f"{DEMO_SESSION}:sistema.0", monitor),
        (["split-window", "-t", f"{DEMO_SESSION}:sistema", "-c", d],
         f"{DEMO_SESSION}:sistema.1", scripts["fake-serve.sh"]),
    ]
    sends = []
    for args, fallback, value in plan:
        command = ["tmux", *args, "-P", "-F", "#{pane_id}"]
        result = _run_tmux(runner, command)
        if result.returncode != 0:
            _kill_quietly(runner)
            raise DemoError(
                "no se pudo crear la demo: tmux "
                f"{' '.join(command[1:4])} falló")
        if value is not None:
            target = (getattr(result, "stdout", "") or "").strip() or fallback
            sends.append((target, value))
            if value == scripts["fake-agent-done.sh"]:
                # Shows the optional role: this pane always asks for review.
                _run_tmux(runner, ["tmux", "set-option", "-p", "-t", target,
                                   "@mool-role", "supervisado"])
    for target, value in sends:
        result = _run_tmux(
            runner, ["tmux", "send-keys", "-t", target,
                     shlex.quote(str(value)), "C-m"])
        if result.returncode != 0:
            _kill_quietly(runner)
            raise DemoError(f"no se pudo iniciar el pane {target}")
    _run_tmux(runner, ["tmux", "select-window", "-t",
                       f"{DEMO_SESSION}:agentes"])
    return script_dir


def _script_dirs() -> list[Path]:
    """Script folders a previous demo left (only ours: prefix and scripts)."""
    parents = {Path(tempfile.gettempdir())}
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        parents.add(Path(base).expanduser())
    out = []
    for parent in parents:
        try:
            for path in parent.glob("mool-demo-*"):
                if path.is_dir() and set(SCRIPT_FILES) >= {
                        child.name for child in path.iterdir()}:
                    out.append(path)
        except OSError:
            continue
    return out


def stop_demo(runner=subprocess.run) -> bool:
    """Kill only the ``mool-demo`` tmux session and remove its scripts."""
    result = _run_tmux(runner, ["tmux", "kill-session", "-t", DEMO_SESSION])
    for path in _script_dirs():
        shutil.rmtree(path, ignore_errors=True)
    return result.returncode == 0
