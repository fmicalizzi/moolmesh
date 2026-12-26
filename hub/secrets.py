"""Secret reading helpers — values are never logged or printed.

Conventions:

- ``<NAME>_FILE`` next to ``<NAME>`` in the environment: the file holds the
  value (e.g. ``GITHUB_TOKEN_FILE``, ``LLM_API_KEY_FILE``, ``OPENAI_API_KEY_FILE``).
- ``file:/path`` and ``env:VAR`` in configuration values (e.g.
  ``[github.tokens] owner = "file:/run/secrets/acme"``).

File content is stripped of leading/trailing whitespace (a trailing newline
is normal after ``docker secret`` or a shell redirect). Unreadable files
return an empty string; callers decide how to warn without ever echoing the
value.
"""
from __future__ import annotations

import os
from pathlib import Path


def read_secret_file(path: str | os.PathLike) -> str:
    """Read a secret from a file (stripped); ``""`` when missing/unreadable."""
    try:
        text = Path(os.path.expanduser(str(path))).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    return text.strip()


def resolve_secret(spec: str | None) -> str:
    """Resolve ``file:`` / ``env:`` specs or return a literal value.

    Never logs the value.
    """
    if spec is None:
        return ""
    value = str(spec).strip()
    if value.startswith("file:"):
        return read_secret_file(value[len("file:"):].strip())
    if value.startswith("env:"):
        return os.environ.get(value[len("env:"):].strip(), "").strip()
    return value


def env_secret(name: str) -> str:
    """Value of ``name`` from ``<name>_FILE`` (if set) or the environment."""
    file_path = os.environ.get(f"{name}_FILE", "").strip()
    if file_path:
        value = read_secret_file(file_path)
        if value:
            return value
    return os.environ.get(name, "").strip()
