"""hub.tmux.category: the programmatic pane category, rule by rule."""
import pytest

from hub.tmux.category import categorize
from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR)


@pytest.mark.parametrize("command,procs,title,expected", [
    ("claude", [], "", CAT_AGENT),
    ("opencode", [], "", CAT_AGENT),
    ("codex", [], "", CAT_AGENT),
    ("qwen", [], "", CAT_AGENT),
    ("gemini", [], "", CAT_AGENT),
    ("cursor-agent", [], "", CAT_AGENT),
    ("pi", [], "", CAT_AGENT),
    ("antigravity", [], "", CAT_AGENT),
    ("bash", ["bash", "opencode"], "", CAT_AGENT),
    ("bash", ["bash", "next-issue.sh", "ship.sh", "opencode"], "", CAT_AGENT),
    ("bash", ["bash", "monitor.sh", "opencode"], "", CAT_AGENT),
    ("bash", ["opencode", "monitor.sh"], "", CAT_AGENT),
    ("htop", [], "", CAT_SYSTEM_MONITOR),
    ("btop", [], "", CAT_SYSTEM_MONITOR),
    ("top", [], "", CAT_SYSTEM_MONITOR),
    ("nvtop", [], "", CAT_SYSTEM_MONITOR),
    ("glances", [], "", CAT_SYSTEM_MONITOR),
    ("atop", [], "", CAT_SYSTEM_MONITOR),
    ("sensors", [], "", CAT_SYSTEM_MONITOR),
    ("nvidia-smi", [], "", CAT_SYSTEM_MONITOR),
    ("bash", ["bash", "htop"], "", CAT_SYSTEM_MONITOR),
    ("watch", [], "", CAT_FLOW_MONITOR),
    ("watch", ["watch", "worker-status.sh"], "", CAT_FLOW_MONITOR),
    ("bash", ["bash", "monitor.sh"], "", CAT_FLOW_MONITOR),
    ("bash", ["bash", "monitor.sh", "tail"], "", CAT_FLOW_MONITOR),
    ("monitor.sh", [], "", CAT_FLOW_MONITOR),
    ("bash", ["bash", "centinela.sh"], "", CAT_SHELL_RUNNING),
    ("bash", ["bash", "estado.py"], "", CAT_SHELL_RUNNING),
    ("bash", ["bash", "dashboard.py"], "", CAT_FLOW_MONITOR),
    ("bash", ["bash", "watch.sh"], "", CAT_FLOW_MONITOR),
    ("python", [], "Dashboard de roles", CAT_FLOW_MONITOR),
    ("python", [], "vigía del flujo", CAT_SHELL_RUNNING),
    ("tail", [], "", CAT_SERVER),
    ("journalctl", [], "", CAT_SERVER),
    ("less", [], "", CAT_SERVER),
    ("lnav", [], "", CAT_SERVER),
    ("bash", ["bash", "tail"], "", CAT_SERVER),
    ("bash", ["bash", "tail", "oc-log.sh"], "", CAT_SERVER),
    ("bash", ["bash", "oc-log.sh"], "", CAT_SERVER),
    ("bash", ["bash", "serve.py"], "", CAT_SERVER),
    ("bash", ["bash", "server.py"], "", CAT_SERVER),
    ("bash", ["bash", "daemon.sh"], "", CAT_SERVER),
    ("uvicorn", [], "", CAT_SERVER),
    ("gunicorn", [], "", CAT_SERVER),
    ("node", [], "", CAT_SERVER),
    ("npm", ["npm", "dev"], "", CAT_SERVER),
    ("pnpm", ["pnpm", "start"], "", CAT_SERVER),
    ("yarn", ["yarn", "dev"], "", CAT_SERVER),
    ("python -m http.server", [], "", CAT_SERVER),
    ("python", ["python", "http.server"], "", CAT_SERVER),
    ("vim", [], "", CAT_EDITOR),
    ("nvim", [], "", CAT_EDITOR),
    ("nano", [], "", CAT_EDITOR),
    ("emacs", [], "", CAT_EDITOR),
    ("hx", [], "", CAT_EDITOR),
    ("bash", ["bash", "nvim"], "", CAT_EDITOR),
    ("ssh", [], "", CAT_SSH),
    ("mosh", [], "", CAT_SSH),
    ("bash", ["bash", "ssh"], "", CAT_SSH),
    ("bash", [], "", CAT_SHELL_IDLE),
    ("zsh", [], "", CAT_SHELL_IDLE),
    ("sh", [], "", CAT_SHELL_IDLE),
    ("fish", [], "", CAT_SHELL_IDLE),
    ("dash", [], "", CAT_SHELL_IDLE),
    ("bash", ["bash", "zsh"], "", CAT_SHELL_IDLE),
    ("bash", ["bash", "pytest"], "", CAT_SHELL_RUNNING),
    ("bash", ["bash", "sleep"], "", CAT_SHELL_RUNNING),
    ("pytest", [], "", CAT_SHELL_RUNNING),
    ("make", [], "", CAT_SHELL_RUNNING),
    ("cargo", [], "", CAT_SHELL_RUNNING),
    ("python", [], "", CAT_SHELL_RUNNING),
    ("npm test", [], "", CAT_SHELL_RUNNING),
    ("", [], "", CAT_OTHER),
    ("   ", [], "", CAT_OTHER),
])
def test_categorize_rules_in_order(command, procs, title, expected):
    assert categorize(command, procs, title) == expected


def test_categorize_real_lab_shapes():
    assert categorize("claude", [], "") == CAT_AGENT
    assert categorize("opencode", [], "") == CAT_AGENT
    assert categorize("bash", ["bash", "opencode"], "") == CAT_AGENT
    assert categorize("bash", ["bash", "monitor.sh"], "") == CAT_FLOW_MONITOR
    assert categorize("bash", ["bash", "tail"], "") == CAT_SERVER
    assert categorize("bash", ["bash", "oc-log.sh"], "") == CAT_SERVER
    assert categorize("watch", ["watch", "worker-status.sh"], "") == CAT_FLOW_MONITOR
    assert categorize("bash", ["bash", "next-issue.sh", "ship.sh", "opencode"], "") == CAT_AGENT
    assert categorize("bash", [], "") == CAT_SHELL_IDLE
    assert categorize("python", [], "") == CAT_SHELL_RUNNING
    assert categorize("htop", [], "") == CAT_SYSTEM_MONITOR


def test_categorize_ignores_paths_and_case():
    assert categorize("/usr/bin/htop", [], "") == CAT_SYSTEM_MONITOR
    assert categorize("CLAUDE", [], "") == CAT_AGENT
    assert categorize("bash", ["/usr/local/bin/opencode"], "") == CAT_AGENT
    assert categorize("bash", ["bash", "/opt/scripts/monitor.sh"], "") == CAT_FLOW_MONITOR
    assert categorize("bash", [], "ESTADO del pipeline") == CAT_SHELL_IDLE


def test_agent_wins_over_everything_else():
    assert categorize("bash", ["monitor.sh", "tail", "opencode"], "") == CAT_AGENT
    assert categorize("watch", ["opencode"], "") == CAT_AGENT
