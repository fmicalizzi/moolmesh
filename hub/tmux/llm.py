"""Qwen (OpenAI-compatible) client for the tmux observer.

Every request is redacted before it leaves the process and the API key is
never logged, returned in an error or stored in a ``repr``.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from hub import USER_AGENT
from hub.log import get as get_logger
from hub.tmux.category import categorize
from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR,
                            CATEGORIES, LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY,
                            LIGHT_RED, LIGHTS, STATE_ACTIVE, STATE_DEAD,
                            STATE_ERROR, STATE_IDLE, STATE_STUCK,
                            STATE_WAITING, Phrase)
from hub.tmux.redact import redact

_log = get_logger("TmuxLLM")


class LLMUnavailable(RuntimeError):
    """No configured LLM server could answer a request."""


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
    """Key for ``server``: ``key_env`` first, then ``key_file``/``key_var``.

    ``key_env`` also honors the ``<NAME>_FILE`` convention (E20 change 7).
    """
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


def _default_transport(url: str, headers: dict[str, str], body: bytes,
                       timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            payload = exc.read()
        except (OSError, ValueError):
            payload = b""
        return exc.code, payload


@dataclass
class _ServerState:
    ok: bool = True
    last_error: str = ""
    inflight: int = 0
    requests: list[float] = field(default_factory=list)


class QwenClient:
    """OpenAI-compatible chat client with failover across servers."""

    def __init__(self, servers: list[LLMServer],
                 transport: Callable[[str, dict[str, str], bytes, float],
                                     tuple[int, bytes]] | None = None,
                 timeout: float = 120, max_per_server: int = 2):
        self.servers = list(servers)
        # At most ``max_per_server`` (or the server's own ``max_concurrent``)
        # requests in flight to each server, also when failover sends a
        # request on to the next one.
        self._slots = [
            threading.BoundedSemaphore(
                max(1, int(server.max_concurrent or max_per_server)))
            for server in self.servers]
        self._states = [_ServerState() for _ in self.servers]
        self._transport = transport or _default_transport
        self._timeout = timeout
        self._lock = threading.RLock()

    def _record_attempt(self, state: _ServerState, now: float) -> None:
        cutoff = now - 60.0
        state.requests = [t for t in state.requests if t >= cutoff]
        state.requests.append(now)

    def _finish(self, state: _ServerState, ok: bool, error: str = "") -> None:
        with self._lock:
            state.ok = ok
            state.last_error = "" if ok else error

    def complete(self, system: str, user: str,
                 max_tokens: int = 200) -> tuple[str, str]:
        """Ask the servers in order and return ``(text, server_name)``."""
        if not self.servers:
            raise LLMUnavailable("sin servidores configurados")
        payload_template: dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        failures: list[str] = []
        for server, state, slot in zip(self.servers, self._states, self._slots):
            body = dict(payload_template)
            body["model"] = server.model
            body_bytes = json.dumps(body).encode("utf-8")
            key = resolve_key(server)
            headers = {
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            }
            if key:
                headers["Authorization"] = f"Bearer {key}"
            timeout = (server.timeout if server.timeout
                       and server.timeout > 0 else self._timeout)
            url = f"{server.url.rstrip('/')}/chat/completions"
            slot.acquire()
            now = time.time()
            with self._lock:
                state.inflight += 1
                self._record_attempt(state, now)
            reason = ""
            try:
                status, raw = self._transport(url, headers, body_bytes,
                                              timeout)
            except (TimeoutError, socket.timeout):
                status, raw = 0, b""
                reason = "timeout"
            except (urllib.error.URLError, http.client.HTTPException, OSError,
                    ValueError) as exc:
                status, raw = 0, b""
                timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or (
                    isinstance(exc, urllib.error.URLError)
                    and isinstance(exc.reason, (TimeoutError, socket.timeout)))
                reason = "timeout" if timed_out else "error de red"
                _log.debug("Qwen %s falló: %s", server.name, type(exc).__name__)
            except Exception as exc:  # injected transports may raise anything
                status, raw = 0, b""
                reason = "error de red"
                _log.debug("Qwen %s falló: %s", server.name, type(exc).__name__)
            finally:
                with self._lock:
                    state.inflight -= 1
                slot.release()

            if status != 200:
                reason = reason or f"HTTP {status}"
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                continue

            try:
                text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                data = json.loads(text)
                content = data["choices"][0]["message"]["content"]
            except (AttributeError, UnicodeDecodeError, json.JSONDecodeError,
                    KeyError, IndexError, TypeError, ValueError):
                reason = "JSON inválido"
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                continue
            if not isinstance(content, str) or not content.strip():
                reason = "respuesta inválida"
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                continue
            self._finish(state, True)
            return content, server.name
        raise LLMUnavailable("; ".join(failures) or "sin servidores configurados")

    def requests_per_min(self) -> float:
        """Requests sent in the last 60 seconds across all servers."""
        now = time.time()
        cutoff = now - 60.0
        with self._lock:
            total = 0
            for state in self._states:
                state.requests = [t for t in state.requests if t >= cutoff]
                total += len(state.requests)
        return float(total)

    def status(self) -> dict[str, Any]:
        """Health and load snapshot for the ``/api/tmux`` document."""
        with self._lock:
            servers = [
                {
                    "name": server.name,
                    "ok": state.ok,
                    "inflight": state.inflight,
                    "last_error": state.last_error,
                    "cloud": not server_is_local(server),
                }
                for server, state in zip(self.servers, self._states)
            ]
        return {"servers": servers, "requests_per_min": self.requests_per_min()}


CATEGORY_LIMITS: dict[str, int] = {
    CAT_AGENT: 120,
    CAT_SYSTEM_MONITOR: 80,
    CAT_FLOW_MONITOR: 60,
    CAT_SERVER: 80,
    CAT_SHELL_RUNNING: 100,
    CAT_SHELL_IDLE: 60,
    CAT_EDITOR: 60,
    CAT_SSH: 60,
    CAT_OTHER: 60,
}

KIND_HINTS: dict[str, str] = {
    CAT_AGENT: "oración de hasta 120 caracteres con la tarea y el último paso; detalle completo",
    CAT_SYSTEM_MONITOR: "una línea de datos de hasta 80 caracteres, sin verbos, p. ej. CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python",
    CAT_FLOW_MONITOR: "una línea corta de hasta 60 caracteres con el resumen de lo que reporta, p. ej. 4 roles: 1 activo, 3 quietos",
    CAT_SERVER: "hasta 80 caracteres: arriba/caído + último evento o error",
    CAT_SHELL_RUNNING: "hasta 100 caracteres: el comando y su avance o resultado",
    CAT_SHELL_IDLE: "frase programática shell · ubicación (no la responde el LLM)",
    CAT_EDITOR: "hasta 60 caracteres, compacta",
    CAT_SSH: "hasta 60 caracteres, compacta",
    CAT_OTHER: "hasta 60 caracteres, compacta",
}


def pane_kind(command: str, title: str) -> str:
    """Compatibility alias: the pane's programmatic category."""
    return categorize(command, [], title)


SYSTEM_PANE = (
    "Recibís la pantalla de un pane de tmux. Respondé SOLO un objeto JSON "
    'con la forma {"frase": "...", "detalle": "...", "categoria": "..."}, sin '
    "texto adicional ni bloque de código. La frase y el detalle van en "
    "español; respetá el formato y el tope de caracteres de la pista. La "
    "frase dice el dato concreto más importante del momento, nunca una frase "
    'genérica como "monitorea el sistema". El detalle resume los datos '
    "concretos que se ven: números, nombres de tests, último comando. No "
    "copies secretos, claves, tokens ni rutas largas. El campo opcional "
    '"categoria" es tu corrección de la categoría programática si la ves '
    "mal; debe ser una de: agente, monitor_sistema, monitor_flujo, servidor, "
    "shell_ejecutando, shell_inactiva, editor, ssh, otro; omitilo si está "
    "bien. Ejemplos: \"CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: "
    "python\", \"4 roles: 1 activo, 3 quietos\", \"claude completó 3 pasos "
    "y espera permiso\"."
)

SYSTEM_SUMMARY = (
    "Recibís las frases de los panes de una ventana de tmux. Respondé solo "
    "una línea en español, de como máximo 120 caracteres, que resuma qué está "
    "pasando en la ventana. No uses JSON, viñetas, comillas ni texto adicional. "
    "No inventes datos ni copies secretos o rutas largas."
)


def _first_json_object(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        start = text.find("{", idx)
        if start == -1:
            return None
        try:
            obj, _end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            idx = start + 1
            continue
        if isinstance(obj, dict):
            return obj
        idx = start + 1


def _llm_category(value) -> str:
    if not isinstance(value, str):
        return ""
    word = value.strip().lower()
    return word if word in CATEGORIES else ""


def _validated_phrase(raw: str, category: str = CAT_OTHER
                      ) -> tuple[str, str, str, str] | None:
    obj = _first_json_object(raw)
    if obj is None:
        return None
    frase = obj.get("frase")
    if not isinstance(frase, str):
        return None
    frase = frase.strip()
    if not frase:
        return None
    motivo = obj.get("motivo", "")
    if not isinstance(motivo, str):
        motivo = str(motivo)
    detalle = obj.get("detalle", "")
    if detalle is None:
        detalle = ""
    elif not isinstance(detalle, str):
        detalle = str(detalle)
    limit = CATEGORY_LIMITS.get(category, 120)
    frase = redact(frase)[:limit]
    return (frase, motivo.strip(), detalle.strip(),
            _llm_category(obj.get("categoria")))


def phrase_for_pane(client: QwenClient, context_text: str,
                    signals_summary: str, category: str = CAT_OTHER,
                    kind: str | None = None) -> Phrase:
    """Ask the LLM for the phrase of one pane (one retry)."""
    if kind is not None:
        category = kind
    cat = category if category in CATEGORIES else CAT_OTHER
    hint = KIND_HINTS.get(cat, KIND_HINTS[CAT_OTHER])
    user = (f"Categoría: {cat}. Formato: {hint}\n"
            f"Señales: {signals_summary}\n\nPantalla del pane:\n{context_text}")
    limit = CATEGORY_LIMITS.get(cat, 120)
    for _attempt in range(2):
        raw, server = client.complete(SYSTEM_PANE, user)
        parsed = _validated_phrase(raw, cat)
        if parsed is not None:
            text, motivo, detalle, llm_category = parsed
            phrase = Phrase(
                text=redact(text)[:limit], light=None,
                reason=redact(motivo), detail=redact(detalle)[:300],
                generated_at=time.time(), server=server)
            phrase.llm_category = llm_category
            return phrase
    phrase = Phrase(text="", error="respuesta inválida del LLM")
    phrase.llm_category = ""
    return phrase


def _one_line(raw: str) -> str:
    text = raw.strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lines = [line for line in lines if not line.startswith("```")]
    if not lines:
        return ""
    line = lines[0]
    if line.startswith(("- ", "* ")):
        line = line[2:].strip()
    return line[:120]


def summary_for_window(client: QwenClient, window_name: str,
                       pane_phrases: list[str]) -> Phrase:
    """Ask the LLM for a one-line window summary built from pane phrases."""
    lines = [p.strip() for p in pane_phrases if isinstance(p, str) and p.strip()]
    if not lines:
        return Phrase(text="", error="sin frases de pane")
    user = f"Ventana: {window_name}\n" + "\n".join(f"- {p}" for p in lines)
    raw, server = client.complete(SYSTEM_SUMMARY, user)
    text = redact(_one_line(raw))
    if not text:
        return Phrase(text="", error="respuesta inválida del LLM")
    return Phrase(text=text, light=None, reason="",
                  generated_at=time.time(), server=server)


_LIGHT_LABELS = {
    LIGHT_RED: "pide permiso",
    LIGHT_AMBER: "espera instrucción",
    LIGHT_GREEN: "trabajando",
    LIGHT_GREY: "inactivo",
}
_STATE_LABELS = {
    STATE_WAITING: "pide permiso",
    STATE_ACTIVE: "trabajando",
    STATE_ERROR: "con error",
    STATE_DEAD: "muerto",
    STATE_STUCK: "trabado",
    STATE_IDLE: "inactivo",
}
_LABEL_ORDER = ("pide permiso", "con error", "trabado", "muerto",
                "espera instrucción", "trabajando", "inactivo")


def fallback_summary(pane_states: list[tuple[str, str]]) -> str:
    """Deterministic window summary used when no LLM phrase exists."""
    if not pane_states:
        return "sin panes"
    counts: dict[str, int] = {}
    for pair in pane_states:
        light = ""
        state = ""
        for value in pair:
            if value in LIGHTS:
                light = value
            elif value in _STATE_LABELS:
                state = value
        label = _LIGHT_LABELS.get(light)
        if label is None:
            label = _STATE_LABELS.get(state, "activo")
        counts[label] = counts.get(label, 0) + 1
    parts = [f"{counts[label]} {label}" for label in _LABEL_ORDER if label in counts]
    parts.extend(f"{counts[label]} {label}" for label in sorted(counts)
                 if label not in _LABEL_ORDER)
    n = len(pane_states)
    return f"{n} pane{'s' if n != 1 else ''}: " + ", ".join(parts)
