"""Shared LLM server definitions, key resolution and locality checks."""
from __future__ import annotations

import ipaddress
import os
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class LLMServer:
    """One OpenAI-compatible endpoint and where its key lives."""
    name: str
    url: str
    model: str
    key_file: str = ""
    key_var: str = ""
    key_env: str = ""
    timeout: float | None = None
    max_concurrent: int | None = None
    local: bool = False


def read_key(path: str, var: str) -> str:
    """Read ``var`` from a .env-style file at ``path`` (``""`` if missing)."""
    if not path or not var:
        return ""
    try:
        text = Path(os.path.expanduser(path)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    value = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export ") or stripped.startswith("export\t"):
            stripped = stripped[len("export"):].lstrip()
        if "=" not in stripped:
            continue
        name, _, raw = stripped.partition("=")
        if name.strip() != var:
            continue
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
            raw = raw[1:-1]
        value = raw
    return value


def resolve_key(server: LLMServer) -> str:
    """Key for ``server``: ``key_env`` first, then ``key_file``/``key_var``."""
    if server.key_env:
        from hub.secrets import env_secret
        value = env_secret(server.key_env)
        if value:
            return value
    return read_key(server.key_file, server.key_var)


_LOCAL_NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "100.64.0.0/10", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10",
))


def _url_host(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "//" + raw
    try:
        return (urllib.parse.urlsplit(raw).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _host_is_local(host: str) -> bool:
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    if host.endswith(".local") or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_private:
        return True
    return any(ip.version == net.version and ip in net
               for net in _LOCAL_NETWORKS)


def server_is_local(server: LLMServer) -> bool:
    """True when the server runs on this machine or a private/Tailscale net."""
    return bool(getattr(server, "local", False)) or _host_is_local(
        _url_host(getattr(server, "url", "")))


def parse_llm_servers(value: Any,
                      warn: Callable[[str], None]) -> list[dict[str, Any]]:
    """Validate a TOML list of LLM servers; malformed input is rejected."""
    if not isinstance(value, list):
        warn("llm_servers")
        return []
    out: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            warn("llm_servers")
            return []
        server: dict[str, Any] = {}
        for key in ("name", "url", "model", "key_file", "key_var", "key_env"):
            raw = item.get(key, "")
            if not isinstance(raw, str):
                warn("llm_servers")
                return []
            server[key] = raw
        if "timeout" in item:
            raw = item["timeout"]
            if (isinstance(raw, bool) or not isinstance(raw, (int, float))
                    or raw <= 0):
                warn("llm_servers")
                return []
            server["timeout"] = float(raw)
        if "max_concurrent" in item:
            raw = item["max_concurrent"]
            if (isinstance(raw, bool) or not isinstance(raw, int)
                    or raw <= 0):
                warn("llm_servers")
                return []
            server["max_concurrent"] = raw
        if "local" in item:
            raw = item["local"]
            if not isinstance(raw, bool):
                warn("llm_servers")
                return []
            server["local"] = raw
        out.append(server)
    return out


def server_from_dict(entry: Any) -> LLMServer:
    """Coerce a config dict or LLMServer into an LLMServer."""
    if isinstance(entry, LLMServer):
        return entry
    if not isinstance(entry, dict):
        raise ValueError("servidor LLM inválido")
    fields = ("name", "url", "model", "key_file", "key_var", "key_env")
    data: dict[str, Any] = {key: entry.get(key, "") or "" for key in fields}
    for key in ("timeout", "max_concurrent", "local"):
        if entry.get(key) is not None:
            data[key] = entry[key]
    return LLMServer(**data)
