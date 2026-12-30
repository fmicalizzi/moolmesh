"""Local OpenAI-compatible LLM client with ordered failover."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from hub import USER_AGENT
from hub.llm_servers import (LLMServer, _host_is_local, _url_host,
                             http_error_reason,
                             request_headers, resolve_key,
                             send_thinking_kwargs, server_from_dict,
                             server_is_local)
from hub.log import get as get_logger

_log = get_logger("LocalLLMClient")


class LocalLLMError(RuntimeError):
    """A local LLM request failed; carries safe diagnostics without keys."""

    def __init__(self, message: str, *, server: str = "",
                 last_error: str = "",
                 attempts: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.server = server
        self.last_error = last_error
        self.attempts = list(attempts or [])


@dataclass
class _ServerState:
    ok: bool = True
    last_error: str = ""
    inflight: int = 0
    requests: list[float] = field(default_factory=list)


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


class LocalLLMClient:
    """OpenAI-compatible local client: ordered failover, bounded concurrency."""

    is_local = True
    FAILOVER_STATUSES = frozenset((0, 502, 503))

    def __init__(self, servers: list[LLMServer | dict[str, Any]],
                 transport: Callable[[str, dict[str, str], bytes, float],
                                     tuple[int, bytes]] | None = None,
                 timeout: float = 120,
                 max_concurrent: int = 3,
                 temperature: float = 0.2):
        if not servers:
            raise ValueError(
                "[llm] provider = \"qwen_local\" requiere [[llm.servers]]")
        normalized: list[LLMServer] = []
        for entry in servers:
            try:
                server = server_from_dict(entry)
            except (TypeError, ValueError) as exc:
                raise ValueError("servidor LLM local inválido") from exc
            if (not server_is_local(server)
                    or not _host_is_local(_url_host(server.url))):
                raise ValueError(
                    f"el servidor LLM '{server.name or server.url}' no es "
                    f"local: {server.url}; qwen_local solo admite servidores "
                    "locales (localhost, red privada o tailnet)")
            normalized.append(server)
        self.servers = normalized
        self._slots = [
            threading.BoundedSemaphore(
                max(1, int(server.max_concurrent or max_concurrent)))
            for server in self.servers]
        self._states = [_ServerState() for _ in self.servers]
        self._transport = transport or _default_transport
        self._timeout = float(timeout)
        self._temperature = float(temperature)
        self._lock = threading.RLock()
        self._local = threading.local()
        self.last_server = ""
        self.last_error = ""
        self.last_attempts: list[dict[str, Any]] = []

    def __repr__(self) -> str:
        return (f"LocalLLMClient(servers={[s.name for s in self.servers]!r}, "
                f"timeout={self._timeout!r})")

    def _finish(self, state: _ServerState, ok: bool, error: str = "") -> None:
        with self._lock:
            state.ok = ok
            state.last_error = "" if ok else error

    def _record_success(self, server: str, last_error: str,
                        attempts: list[dict[str, Any]]) -> None:
        with self._lock:
            self.last_server = server
            self.last_error = last_error
            self.last_attempts = attempts
        self._local.last_server = server
        self._local.last_error = last_error
        self._local.last_attempts = attempts

    def _record_failure(self, last_error: str,
                        attempts: list[dict[str, Any]]) -> None:
        with self._lock:
            self.last_server = ""
            self.last_error = last_error
            self.last_attempts = attempts
        self._local.last_server = ""
        self._local.last_error = last_error
        self._local.last_attempts = attempts

    @property
    def last_call_server(self) -> str:
        return getattr(self._local, "last_server", self.last_server)

    @property
    def last_call_error(self) -> str:
        return getattr(self._local, "last_error", self.last_error)

    def with_max_concurrent(self, limit: int) -> "LocalLLMClient":
        cap = max(1, int(limit))
        servers = [
            replace(
                server,
                max_concurrent=(min(server.max_concurrent, cap)
                                if server.max_concurrent else cap),
            )
            for server in self.servers
        ]
        return LocalLLMClient(
            servers, transport=self._transport, timeout=self._timeout,
            max_concurrent=cap, temperature=self._temperature)

    def chat(self, messages: list[dict], max_tokens: int = 500) -> str:
        text, _ = self.chat_with_server(messages, max_tokens=max_tokens)
        return text

    def chat_with_server(self, messages: list[dict],
                         max_tokens: int = 500) -> tuple[str, str]:
        payload_template: dict[str, Any] = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": self._temperature,
            "stream": False,
        }
        failures: list[str] = []
        attempts: list[dict[str, Any]] = []
        last_reason = ""
        last_server = ""
        for server, state, slot in zip(self.servers, self._states, self._slots):
            body = dict(payload_template)
            body["model"] = server.model
            # Servers here are always local: the vLLM kwargs go by default;
            # ``thinking_kwargs = false`` suppresses them.
            if send_thinking_kwargs(server):
                body["chat_template_kwargs"] = {"enable_thinking": False}
            body_bytes = json.dumps(body).encode("utf-8")
            key = resolve_key(server)
            # Fixed ``headers`` apply; ``session_header`` is tmux-only.
            headers = request_headers(server, key=key, user_agent=USER_AGENT)
            timeout = (server.timeout if server.timeout
                       and server.timeout > 0 else self._timeout)
            url = f"{server.url.rstrip('/')}/chat/completions"
            slot.acquire()
            now = time.time()
            with self._lock:
                state.inflight += 1
                state.requests = [t for t in state.requests
                                  if t >= now - 60.0]
                state.requests.append(now)
            reason = ""
            try:
                status, raw = self._transport(url, headers, body_bytes,
                                              timeout)
            except (TimeoutError, socket.timeout):
                status, raw, reason = 0, b"", "timeout"
            except urllib.error.URLError as exc:
                status, raw = 0, b""
                timed_out = isinstance(
                    exc.reason, (TimeoutError, socket.timeout))
                reason = "timeout" if timed_out else "error de red"
                _log.debug("LLM local %s falló: %s", server.name,
                           type(exc).__name__)
            except (http.client.HTTPException, OSError, ValueError) as exc:
                status, raw, reason = 0, b"", "error de red"
                _log.debug("LLM local %s falló: %s", server.name,
                           type(exc).__name__)
            except Exception as exc:
                status, raw, reason = 0, b"", "error de red"
                _log.debug("LLM local %s falló: %s", server.name,
                           type(exc).__name__)
            finally:
                with self._lock:
                    state.inflight -= 1
                slot.release()

            if status != 200:
                # Readable reason (JSON code/message), never the key or a
                # plain-text body; ``HTTP <status>`` stays its prefix.
                reason = reason or http_error_reason(status, raw, key)
                if status not in self.FAILOVER_STATUSES:
                    self._finish(state, False, reason)
                    attempts.append({"server": server.name,
                                     "error": reason, "failover": False})
                    self._record_failure(f"{server.name}: {reason}", attempts)
                    raise LocalLLMError(
                        f"{server.name}: {reason}", server=server.name,
                        last_error=reason, attempts=attempts)
                self._finish(state, False, reason)
                failures.append(f"{server.name}: {reason}")
                attempts.append({"server": server.name, "error": reason,
                                 "failover": True})
                last_reason = reason
                last_server = server.name
                continue

            try:
                text = (raw.decode("utf-8")
                        if isinstance(raw, (bytes, bytearray)) else raw)
                data = json.loads(text)
                content = data["choices"][0]["message"]["content"]
            except (AttributeError, UnicodeDecodeError, json.JSONDecodeError,
                    KeyError, IndexError, TypeError, ValueError):
                reason = "JSON inválido"
                self._finish(state, False, reason)
                attempts.append({"server": server.name, "error": reason,
                                 "failover": False})
                self._record_failure(f"{server.name}: {reason}", attempts)
                raise LocalLLMError(
                    f"{server.name}: {reason}", server=server.name,
                    last_error=reason, attempts=attempts)
            if not isinstance(content, str) or not content.strip():
                reason = "respuesta inválida"
                self._finish(state, False, reason)
                attempts.append({"server": server.name, "error": reason,
                                 "failover": False})
                self._record_failure(f"{server.name}: {reason}", attempts)
                raise LocalLLMError(
                    f"{server.name}: {reason}", server=server.name,
                    last_error=reason, attempts=attempts)
            self._finish(state, True)
            attempts.append({"server": server.name, "error": "",
                             "failover": False})
            previous = f"{last_server}: {last_reason}" if last_server else ""
            self._record_success(server.name, previous, attempts)
            return content, server.name

        message = "; ".join(failures) or "sin servidores configurados"
        self._record_failure(
            f"{last_server}: {last_reason}" if last_server else message,
            attempts)
        raise LocalLLMError(message, server=last_server,
                            last_error=last_reason or message,
                            attempts=attempts)

    def status(self) -> dict[str, Any]:
        with self._lock:
            servers = [
                {
                    "name": server.name,
                    "ok": state.ok,
                    "inflight": state.inflight,
                    "last_error": state.last_error,
                    "local": server_is_local(server),
                }
                for server, state in zip(self.servers, self._states)
            ]
            return {
                "servers": servers,
                "last_server": self.last_server,
                "last_error": self.last_error,
            }
