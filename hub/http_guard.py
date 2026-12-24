"""Shared HTTP hardening: Host header validation and one-shot warnings."""
from __future__ import annotations

import json
import socket
import threading

from hub.log import get

log = get("http_guard")

_warned_lock = threading.Lock()
_warned_hosts: set[str] = set()

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
_UNSPECIFIED_BINDS = ("", "0.0.0.0", "::", "*")


def _normalize_host(value: object) -> str:
    """Lowercase a Host value and drop its port (and IPv6 brackets)."""
    host = str(value or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return ""
        tail = host[end + 1:]
        if tail and not tail.startswith(":"):
            return ""
        return host[1:end]
    if host.count(":") > 1:
        return host
    if ":" in host:
        name, _port = host.rsplit(":", 1)
        return name.strip()
    return host


def host_allowed(host_header: str | None, bind_host: str | None = "",
                 allowed_hosts=None) -> bool:
    """True when ``host_header`` is local, the bind host, this machine or listed."""
    host = _normalize_host(host_header)
    if not host:
        return False
    if host in _LOCAL_HOSTS:
        return True
    bind = _normalize_host(bind_host)
    if bind not in _UNSPECIFIED_BINDS and host == bind:
        return True
    try:
        machine = _normalize_host(socket.gethostname())
    except OSError:
        machine = ""
    if machine and host == machine:
        return True
    for entry in allowed_hosts or ():
        if isinstance(entry, str) and _normalize_host(entry) == host:
            return True
    return False


def warn_host_once(host_header: str | None) -> None:
    host = _normalize_host(host_header)[:200] or "(ausente)"
    with _warned_lock:
        if host in _warned_hosts:
            return
        _warned_hosts.add(host)
    log.warning("cabecera Host rechazada: %s", host)


def reject_bad_host(handler, bind_host: str | None = "",
                    allowed_hosts=None) -> bool:
    """True when the request Host is allowed; else send 421 JSON and return False."""
    headers = getattr(handler, "headers", None)
    raw = headers.get("Host") if headers is not None else None
    if host_allowed(raw, bind_host, allowed_hosts):
        return True
    warn_host_once(raw)
    body = json.dumps(
        {"ok": False, "error": "Host no permitido"}).encode("utf-8")
    handler.send_response(421)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return False
