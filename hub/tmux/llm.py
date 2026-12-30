"""Qwen (OpenAI-compatible) client for the tmux observer.

Every request is redacted before it leaves the process and the API key is
never logged, returned in an error or stored in a ``repr``.
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from hub import USER_AGENT
from hub.llm_servers import (SALT_MIN_BYTES, LLMServer, http_error_reason,
                             load_or_create_salt, read_key, request_headers,
                             resolve_key, retry_after_seconds,
                             send_thinking_kwargs, server_is_local)
from hub.log import get as get_logger
from hub.tmux.category import categorize
from hub.tmux.model import (CAT_AGENT, CAT_EDITOR, CAT_FLOW_MONITOR,
                            CAT_OTHER, CAT_SERVER, CAT_SHELL_IDLE,
                            CAT_SHELL_RUNNING, CAT_SSH, CAT_SYSTEM_MONITOR,
                            CATEGORIES, Phrase)
from hub.tmux.redact import redact
from hub.tmux.summary import (SUMMARY_BULLET_LIMIT, SUMMARY_FULL_LIMIT,
                              SUMMARY_LIMIT, SUMMARY_MAX_BULLETS, collapse,
                              cut_words, fallback_summary)

_log = get_logger("TmuxLLM")



# The v2 summary is a JSON object with up to 4 bullets (~160 chars), a long
# text (~400 chars) and the 120-char line: 200 tokens (the per-pane default)
# truncates it and every reply fails validation.
SUMMARY_MAX_TOKENS = 900

class LLMUnavailable(RuntimeError):
    """No configured LLM server could answer a request."""


def _default_transport(url: str, headers: dict[str, str], body: bytes,
                       timeout: float) -> tuple[int, bytes, dict[str, str]]:
    """POST and return ``(status, body, response headers)``.

    Injected transports may return just ``(status, body)``.
    """
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        try:
            payload = exc.read()
        except (OSError, ValueError):
            payload = b""
        resp_headers = dict(exc.headers.items()) if exc.headers else {}
        return exc.code, payload, resp_headers


@dataclass
class _ServerState:
    ok: bool = True
    last_error: str = ""
    inflight: int = 0
    requests: list[float] = field(default_factory=list)
    # A 429/503 with ``Retry-After``: the server is skipped (failover goes
    # on to the next one) until this time; no retry loop.
    cooldown_until: float = 0.0


class QwenClient:
    """OpenAI-compatible chat client with failover across servers."""

    def __init__(self, servers: list[LLMServer],
                 transport: Callable[[str, dict[str, str], bytes, float],
                                     tuple] | None = None,
                 timeout: float = 120, max_per_server: int = 2,
                 salt_path=None):
        self.servers = list(servers)
        # Salt for the per-conversation session header: read (or created,
        # 0600) only when some server configures ``session_header``.
        self._salt_path = salt_path
        self._salt: bytes | None = None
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

    def _session_salt(self) -> bytes:
        with self._lock:
            if self._salt is None:
                self._salt = load_or_create_salt(self._salt_path)
            if len(self._salt) < SALT_MIN_BYTES:
                raise ValueError("sal de sesión inválida")
            return self._salt

    def complete(self, system: str, user: str,
                 max_tokens: int = 200,
                 conversation: str | None = None) -> tuple[str, str]:
        """Ask the servers in order and return ``(text, server_name)``.

        ``conversation`` is a stable internal key (a window or a pane) used
        only for servers with ``session_header``: they receive a salted hash
        of it, never the key itself.
        """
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
        }
        failures: list[str] = []
        for server, state, slot in zip(self.servers, self._states, self._slots):
            with self._lock:
                cooling = state.cooldown_until > time.time()
            if cooling:
                reason = "en espera (Retry-After)"
                failures.append(f"{server.name}: {reason}")
                continue
            body = dict(payload_template)
            body["model"] = server.model
            if send_thinking_kwargs(server):
                body["chat_template_kwargs"] = {"enable_thinking": False}
            body_bytes = json.dumps(body).encode("utf-8")
            key = resolve_key(server)
            try:
                salt = (self._session_salt()
                        if getattr(server, "session_header", "")
                        and conversation else None)
                headers = request_headers(
                    server, key=key, user_agent=USER_AGENT,
                    conversation=conversation, salt=salt)
            except ValueError:
                # A salt under 16 bytes is an error, never an omitted header.
                reason = "sal de sesión inválida"
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                continue
            timeout = (server.timeout if server.timeout
                       and server.timeout > 0 else self._timeout)
            url = f"{server.url.rstrip('/')}/chat/completions"
            slot.acquire()
            now = time.time()
            with self._lock:
                state.inflight += 1
                self._record_attempt(state, now)
            reason = ""
            resp_headers: Any = None
            try:
                result = self._transport(url, headers, body_bytes, timeout)
                status, raw = result[0], result[1]
                if len(result) > 2:
                    resp_headers = result[2]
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
                # One attempt per server and request, then failover (no
                # retry loop); a readable reason without key or raw body.
                reason = reason or http_error_reason(status, raw, key)
                wait = (retry_after_seconds(resp_headers)
                        if status in (429, 503) else 0.0)
                with self._lock:
                    if wait:
                        state.cooldown_until = time.time() + wait
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                continue

            try:
                text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                data = json.loads(text)
                # A reasoning model may answer only ``reasoning_content``
                # with an empty ``content``: that is an invalid reply and
                # the request fails over to the next server.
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
    "Recibís las frases de los panes de una ventana de tmux. Respondé SOLO un "
    'objeto JSON con la forma {"resumen": "...", "vinetas": [{"pane": 0, '
    '"texto": "..."}], "completo": "..."}, sin texto adicional ni bloque de '
    'código. "resumen" es una línea en español de como máximo 120 '
    'caracteres que resuma qué está pasando en la ventana. "vinetas" tiene '
    'una entrada por pane relevante, como máximo 4, con "pane" igual al '
    'número de pane de la lista y "texto" en español de como máximo 160 '
    'caracteres. "completo" es un texto en español más largo, de hasta 400 '
    "caracteres. No inventes datos ni copies secretos, claves, tokens ni "
    "rutas largas. Usá solo hechos que estén en las frases: no especules "
    "sobre causas, motivos ni intenciones, y no uses expresiones como "
    "'lo que sugiere', 'probablemente', 'parece que', 'posiblemente' ni "
    "similares."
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


def _complete(client, system: str, user: str, *, max_tokens: int | None = None,
              conversation: str | None = None) -> tuple[str, str]:
    """``client.complete`` passing the conversation key to a QwenClient."""
    kwargs: dict[str, Any] = {}
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if conversation and isinstance(client, QwenClient):
        kwargs["conversation"] = conversation
    return client.complete(system, user, **kwargs)


def phrase_for_pane(client: QwenClient, context_text: str,
                    signals_summary: str, category: str = CAT_OTHER,
                    kind: str | None = None, *,
                    conversation: str | None = None) -> Phrase:
    """Ask the LLM for the phrase of one pane (one retry).

    ``conversation``: stable internal pane key for the session header.
    """
    if kind is not None:
        category = kind
    cat = category if category in CATEGORIES else CAT_OTHER
    hint = KIND_HINTS.get(cat, KIND_HINTS[CAT_OTHER])
    user = (f"Categoría: {cat}. Formato: {hint}\n"
            f"Señales: {signals_summary}\n\nPantalla del pane:\n{context_text}")
    limit = CATEGORY_LIMITS.get(cat, 120)
    for _attempt in range(2):
        raw, server = _complete(client, SYSTEM_PANE, user,
                                conversation=conversation)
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
    return cut_words(line, SUMMARY_LIMIT)


def _validated_summary(raw: str, pane_phrases: list[str]
                       ) -> tuple[str, list[str], list[int], str] | None:
    obj = _first_json_object(raw)
    if obj is None:
        return None
    resumen = obj.get("resumen")
    completo = obj.get("completo")
    vinetas = obj.get("vinetas")
    if (not isinstance(resumen, str) or not isinstance(completo, str)
            or not isinstance(vinetas, list)):
        return None
    resumen = cut_words(redact(collapse(resumen)), SUMMARY_LIMIT)
    completo = cut_words(redact(collapse(completo)), SUMMARY_FULL_LIMIT)
    if not resumen or not completo:
        return None
    present = {index for index, phrase in enumerate(pane_phrases)
               if isinstance(phrase, str) and phrase.strip()}
    if present and not vinetas:
        return None
    bullets: list[str] = []
    bullet_panes: list[int] = []
    seen: set[int] = set()
    for entry in vinetas:
        if not isinstance(entry, dict):
            return None
        pane = entry.get("pane")
        texto = entry.get("texto")
        if isinstance(pane, bool) or not isinstance(pane, int):
            return None
        if pane not in present:
            return None
        if not isinstance(texto, str):
            return None
        texto = cut_words(redact(collapse(texto)), SUMMARY_BULLET_LIMIT)
        if not texto:
            return None
        if pane in seen or len(bullets) >= SUMMARY_MAX_BULLETS:
            continue
        seen.add(pane)
        bullets.append(texto)
        bullet_panes.append(pane)
    return resumen, bullets, bullet_panes, completo


def summary_for_window(client: QwenClient, window_name: str,
                       pane_phrases: list[str], *,
                       now: float | None = None,
                       conversation: str | None = None) -> Phrase:
    """Ask the LLM for the window summary: one line, bullets and a longer text.

    One JSON request (``resumen``, ``vinetas``, ``completo``) is validated as a
    whole; an invalid reply returns an empty phrase with the error and the
    service falls back to its deterministic summary.
    """
    lines = []
    for index, phrase in enumerate(pane_phrases):
        if isinstance(phrase, str) and phrase.strip():
            lines.append(f"- pane {index}: {phrase.strip()}")
    if not lines:
        return Phrase(text="", error="sin frases de pane")
    user = f"Ventana: {window_name}\n" + "\n".join(lines)
    raw, server = _complete(client, SYSTEM_SUMMARY, user,
                            max_tokens=SUMMARY_MAX_TOKENS,
                            conversation=conversation)
    parsed = _validated_summary(raw, pane_phrases)
    generated = time.time() if now is None else float(now)
    if parsed is None:
        return Phrase(text="", error="respuesta inválida del LLM",
                      generated_at=generated, server=server)
    text, bullets, bullet_panes, completo = parsed
    return Phrase(text=text, light=None, reason="", generated_at=generated,
                  server=server, bullets=bullets, full_text=completo,
                  bullet_panes=bullet_panes)
