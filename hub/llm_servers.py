"""Shared LLM server definitions, key resolution and locality checks."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import urllib.parse
from dataclasses import dataclass, field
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
    # Fixed extra HTTP headers (never secrets: auth-looking names are
    # dropped; the key only comes from key_env/key_file/key_var).
    headers: dict[str, str] = field(default_factory=dict)
    # Optional per-conversation header: ``session_prefix`` + a salted hash of
    # the conversation key (stable for one window/pane, never random).
    session_header: str = ""
    session_prefix: str = ""
    # ``chat_template_kwargs: {"enable_thinking": false}``: None = only for
    # local servers (vLLM), True = always, False = never.
    thinking_kwargs: bool | None = None

    def __repr__(self) -> str:  # never show header values or key sources
        return (f"LLMServer(name={self.name!r}, url={self.url!r}, "
                f"model={self.model!r})")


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


# ---------------------------------------------------------------------------
# Extra headers, per-conversation session header and thinking kwargs
# ---------------------------------------------------------------------------

_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}$")
_SESSION_PREFIX_RE = re.compile(r"^[A-Za-z0-9_.:-]{0,32}$")
# Header names MoolMesh sets itself or that carry credentials.
_RESERVED_HEADERS = frozenset((
    "content-type", "content-length", "user-agent", "host", "connection",
    "transfer-encoding", "accept-encoding"))
_SECRET_HEADER_EXACT = frozenset((
    "authorization", "proxy-authorization", "cookie", "set-cookie"))
_SECRET_HEADER_PARTS = ("key", "token", "secret", "auth", "passw",
                        "credential", "cookie")
HEADER_VALUE_MAX = 512


def header_looks_secret(name: str) -> bool:
    """True when a header name looks like it carries a credential."""
    low = str(name or "").strip().lower()
    return low in _SECRET_HEADER_EXACT or any(
        part in low for part in _SECRET_HEADER_PARTS)


def _header_name_problem(name: Any) -> str:
    if not isinstance(name, str) or not _HEADER_NAME_RE.match(name):
        return "nombre de cabecera inválido"
    if header_looks_secret(name):
        return ("parece un secreto; la clave va solo en "
                "key_env/key_file/key_var")
    if name.lower() in _RESERVED_HEADERS:
        return "cabecera reservada por MoolMesh"
    return ""


def clean_headers(value: Any,
                  warn: Callable[[str], None] | None = None
                  ) -> dict[str, str]:
    """Validated fixed headers; invalid or auth-looking ones are dropped."""
    if not isinstance(value, dict):
        if value not in (None, {}) and warn is not None:
            warn("llm_servers.headers (debe ser una tabla)")
        return {}
    out: dict[str, str] = {}
    for name, raw in value.items():
        problem = _header_name_problem(name)
        if not problem and not isinstance(raw, str):
            problem = "el valor debe ser texto"
        if not problem and (any(ch in raw for ch in "\r\n\0")
                            or len(raw) > HEADER_VALUE_MAX):
            problem = "valor con saltos de línea o demasiado largo"
        if problem:
            if warn is not None:
                label = name if isinstance(name, str) and _HEADER_NAME_RE.match(
                    name) else "?"
                warn(f"llm_servers.headers.{label} ({problem})")
            continue
        out[name] = raw
    return out


def clean_session_header(value: Any,
                         warn: Callable[[str], None] | None = None) -> str:
    """Validated ``session_header`` name (``""`` when unset or invalid)."""
    if value in (None, ""):
        return ""
    problem = _header_name_problem(value)
    if problem:
        if warn is not None:
            warn(f"llm_servers.session_header ({problem})")
        return ""
    return value


def clean_session_prefix(value: Any,
                         warn: Callable[[str], None] | None = None) -> str:
    """Validated ``session_prefix`` (letters, digits, ``_.:-``; ≤ 32)."""
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not _SESSION_PREFIX_RE.match(value):
        if warn is not None:
            warn("llm_servers.session_prefix (solo letras, dígitos y _.:-, "
                 "hasta 32)")
        return ""
    return value


def send_thinking_kwargs(server: LLMServer) -> bool:
    """Send ``chat_template_kwargs`` (vLLM-only) to ``server``?

    Default: only to local/tailnet servers; ``thinking_kwargs`` forces it.
    """
    forced = getattr(server, "thinking_kwargs", None)
    if isinstance(forced, bool):
        return forced
    return server_is_local(server)


SALT_FILENAME = "llm-session-salt"


def default_salt_path() -> Path:
    """Per-installation salt for session ids (``~/.moolmesh``, 0600)."""
    return Path.home() / ".moolmesh" / SALT_FILENAME


def load_or_create_salt(path: Path | None = None) -> bytes:
    """Read the session salt, creating it once (32 random bytes, 0600).

    The salt is never logged. On any filesystem error an in-memory salt is
    returned (ids are then stable only for this process).
    """
    target = Path(path) if path is not None else default_salt_path()
    try:
        data = target.read_text(encoding="ascii").strip()
        if len(data) >= 32:
            return bytes.fromhex(data)
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    fresh = secrets.token_hex(32)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process created it first: use theirs.
        try:
            return bytes.fromhex(target.read_text(encoding="ascii").strip())
        except (OSError, ValueError, UnicodeDecodeError):
            return bytes.fromhex(fresh)
    except OSError:
        return bytes.fromhex(fresh)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(fresh + "\n")
        try:
            os.chmod(target, 0o600)
        except OSError:  # pragma: no cover - best effort on Windows
            pass
    except OSError:
        pass
    return bytes.fromhex(fresh)


SESSION_HASH_CHARS = 32


def session_value(prefix: str, salt: bytes, conversation: str) -> str:
    """``prefix`` + salted hash of the conversation key (no names visible)."""
    digest = hashlib.sha256(
        b"moolmesh-llm-session\0" + salt + b"\0"
        + str(conversation).encode("utf-8")).hexdigest()
    return f"{prefix}{digest[:SESSION_HASH_CHARS]}"


def request_headers(server: LLMServer, *, key: str = "",
                    user_agent: str = "", conversation: str | None = None,
                    salt: bytes | None = None) -> dict[str, str]:
    """HTTP headers for one chat request to ``server``."""
    headers = {"Content-Type": "application/json"}
    if user_agent:
        headers["User-Agent"] = user_agent
    for name, value in clean_headers(getattr(server, "headers", None)).items():
        headers[name] = value
    session_header = clean_session_header(
        getattr(server, "session_header", ""))
    if session_header and conversation and salt:
        headers[session_header] = session_value(
            clean_session_prefix(getattr(server, "session_prefix", "")),
            salt, conversation)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


# ---------------------------------------------------------------------------
# Readable HTTP errors (never the key, never raw bodies)
# ---------------------------------------------------------------------------

_STATUS_LABELS = {
    400: "petición rechazada",
    401: "no autorizado",
    402: "sin saldo",
    403: "prohibido",
    404: "no encontrado",
    408: "timeout",
    429: "rate limit",
    500: "error del servidor",
    502: "bad gateway",
    503: "no disponible",
    504: "gateway timeout",
}
_CODE_HINTS = {
    "ip_not_allowed": "IP no permitida",
    "rate_limit_exceeded": "límite de peticiones",
    "insufficient_quota": "cuota agotada",
    "invalid_api_key": "clave inválida",
    "model_not_found": "modelo inexistente",
}
_CODE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,48}$")
_BEARER_RE = re.compile(r"(?i)bearer\s+\S+")
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{24,}")
ERROR_MESSAGE_MAX = 100


def _scrub(text: str, key: str) -> str:
    out = str(text)
    if key:
        out = out.replace(key, "***")
    out = _BEARER_RE.sub("Bearer ***", out)
    out = _LONG_TOKEN_RE.sub("***", out)
    if key:
        out = out.replace(key, "***")
    out = "".join(ch if ch.isprintable() else " " for ch in out)
    out = " ".join(out.split())
    if len(out) > ERROR_MESSAGE_MAX:
        out = out[:ERROR_MESSAGE_MAX - 1].rstrip() + "…"
    return out


def _error_fields(raw: Any) -> tuple[str, str]:
    """``(code, message)`` from an OpenAI-style JSON error body."""
    try:
        text = (raw.decode("utf-8", "replace")
                if isinstance(raw, (bytes, bytearray)) else str(raw or ""))
        data = json.loads(text[:65536])
    except (ValueError, TypeError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    err = data.get("error", data)
    if isinstance(err, str):
        return (err, "") if _CODE_RE.match(err) else ("", err)
    if not isinstance(err, dict):
        return "", ""
    code = ""
    for name in ("code", "type", "error"):
        value = err.get(name)
        if isinstance(value, str) and _CODE_RE.match(value):
            code = value
            break
    message = err.get("message")
    return code, message if isinstance(message, str) else ""


def http_error_reason(status: int, raw: Any = b"", key: str = "") -> str:
    """Readable per-server error for a non-200 reply.

    ``HTTP 429 rate limit``, ``HTTP 403 ip_not_allowed (IP no permitida)``…
    The code/message come from a JSON error body when present; plain-text
    bodies are never echoed, and the key / Bearer values never appear.
    """
    reason = f"HTTP {int(status)}"
    if not status:
        return reason
    code, message = _error_fields(raw)
    if code:
        code = _scrub(code, key)
        hint = _CODE_HINTS.get(code.lower())
        reason += f" {code}" + (f" ({hint})" if hint else "")
    elif int(status) in (401, 402, 403, 429):
        reason += f" {_STATUS_LABELS[int(status)]}"
    if int(status) == 429 and "rate limit" not in reason:
        reason += " (rate limit)"
    if message:
        cleaned = _scrub(message, key)
        if cleaned and cleaned.lower() not in reason.lower():
            reason += f": {cleaned}"
    return reason


RETRY_AFTER_MAX = 900.0


def retry_after_seconds(headers: Any) -> float:
    """Seconds from a ``Retry-After`` header (0 when absent/invalid)."""
    if not headers:
        return 0.0
    try:
        items = headers.items()
    except AttributeError:
        return 0.0
    for name, value in items:
        if str(name).lower() != "retry-after":
            continue
        try:
            seconds = float(str(value).strip())
        except ValueError:
            return 0.0
        if seconds != seconds or seconds <= 0:
            return 0.0
        return min(seconds, RETRY_AFTER_MAX)
    return 0.0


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
        # New optional fields: an invalid value is dropped with a warning
        # (the server itself stays usable).
        if "headers" in item:
            headers = clean_headers(item["headers"], warn)
            if headers:
                server["headers"] = headers
        if "session_header" in item:
            name = clean_session_header(item["session_header"], warn)
            if name:
                server["session_header"] = name
        if "session_prefix" in item:
            prefix = clean_session_prefix(item["session_prefix"], warn)
            if prefix and server.get("session_header"):
                server["session_prefix"] = prefix
            elif prefix:
                warn("llm_servers.session_prefix (sin session_header)")
        if "thinking_kwargs" in item:
            raw = item["thinking_kwargs"]
            if isinstance(raw, bool):
                server["thinking_kwargs"] = raw
            else:
                warn("llm_servers.thinking_kwargs (debe ser true o false)")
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
    for key in ("timeout", "max_concurrent", "local", "thinking_kwargs"):
        if entry.get(key) is not None:
            data[key] = entry[key]
    if entry.get("headers"):
        data["headers"] = clean_headers(entry["headers"])
    for key in ("session_header", "session_prefix"):
        if entry.get(key):
            data[key] = str(entry[key])
    return LLMServer(**data)
