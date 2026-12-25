"""Tmux-only HTTP server: the /tmux page and its small JSON API."""
from __future__ import annotations

import http.server
import json
import math
import signal
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from hub.http_guard import reject_bad_host
from hub.log import get
from hub.tmux.activity import activity_document
from hub.tmux.filters import filter_document, parse_tmux_filter
from hub.tmux.schema import api_schema
from hub.tmux.service import TmuxService

log = get("tmux.http")

_STATIC_DIR = Path(__file__).parent.parent / "dashboard" / "static"
MAX_WRITE_BODY = 16 * 1024
WRITE_PATHS = ("/api/tmux/seen", "/api/tmux/mute", "/api/tmux/order")


def _header(headers, name: str) -> str | None:
    if headers is None:
        return None
    if hasattr(headers, "items"):
        for key, value in headers.items():
            if str(key).lower() == name.lower():
                if isinstance(value, (list, tuple)):
                    return str(value[0]) if value else None
                return str(value)
    return None


def check_write_request(headers, body) -> tuple[int, dict]:
    """Validate a write request: JSON content type, same origin, size, JSON."""
    content_type = (_header(headers, "Content-Type") or "")
    if content_type.split(";", 1)[0].strip().lower() != "application/json":
        return 415, {"ok": False,
                     "error": "Content-Type debe ser application/json"}
    origin = _header(headers, "Origin")
    if origin is not None:
        host = (_header(headers, "Host") or "").strip().lower()
        parsed = urlparse(origin.strip())
        if (parsed.scheme not in ("http", "https") or not parsed.netloc
                or parsed.netloc.lower() != host):
            return 403, {"ok": False, "error": "origen no permitido"}
    if isinstance(body, str):
        raw = body.encode("utf-8")
    else:
        raw = bytes(body or b"")
    if len(raw) > MAX_WRITE_BODY:
        return 400, {"ok": False, "error": "cuerpo demasiado grande"}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return 400, {"ok": False, "error": "JSON inválido"}
    if not isinstance(payload, dict):
        return 400, {"ok": False, "error": "se espera un objeto JSON"}
    return 200, payload


def read_request_body(headers, stream) -> bytes:
    """Read at most MAX_WRITE_BODY + 1 bytes of the request body."""
    raw_length = _header(headers, "Content-Length")
    try:
        length = int(raw_length) if raw_length is not None else 0
    except (TypeError, ValueError):
        return b""
    if length <= 0:
        return b""
    return stream.read(min(length, MAX_WRITE_BODY + 1))


def handle_write(service, path: str, payload: dict) -> tuple[int, dict]:
    """Run the write endpoint body after check_write_request passed."""
    if path == "/api/tmux/seen":
        if "keys" in payload:
            keys = payload.get("keys")
            if not isinstance(keys, list) or any(
                    not isinstance(key, str) for key in keys):
                return 400, {"ok": False,
                             "error": "keys debe ser una lista de strings"}
            marked = service.mark_seen(keys)
            return 200, {"ok": True, "marked": int(marked)}
        if "window" in payload:
            window = payload.get("window")
            if not isinstance(window, str) or not window:
                return 400, {"ok": False, "error": "window inválido"}
            marked = service.mark_window_seen(window)
            return 200, {"ok": True, "marked": int(marked)}
        return 400, {"ok": False, "error": "se espera keys o window"}
    if path == "/api/tmux/mute":
        key = payload.get("key")
        muted = payload.get("muted")
        if not isinstance(key, str) or not isinstance(muted, bool):
            return 400, {"ok": False, "error": "se espera key y muted"}
        if not service.set_muted(key, muted):
            return 400, {"ok": False, "error": "clave inválida"}
        return 200, {"ok": True, "muted": muted}
    if path == "/api/tmux/order":
        host = payload.get("host")
        session = payload.get("session")
        if (not isinstance(host, str) or not host
                or not isinstance(session, str) or not session):
            return 400, {"ok": False, "error": "se espera host y session"}
        if payload.get("reset") is True:
            if not service.reset_order(host, session):
                return 400, {"ok": False, "error": "host o sesión inválidos"}
            return 200, {"ok": True}
        if "order" in payload:
            order = payload.get("order")
            if not isinstance(order, list) or any(
                    not isinstance(key, str) for key in order):
                return 400, {"ok": False,
                             "error": "order debe ser una lista de strings"}
            if not service.set_order(host, session, order):
                return 400, {"ok": False, "error": "orden inválido"}
            return 200, {"ok": True}
        return 400, {"ok": False, "error": "se espera order o reset"}
    return 404, {"ok": False, "error": "no encontrado"}


def parse_since(query: str) -> float | None:
    """Parse ``?since=<epoch>``; missing or invalid means no lower bound."""
    raw = parse_qs(query or "").get("since", [""])[0]
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def parse_before(query: str) -> float | None:
    """Parse ``?before=<epoch>``; missing or invalid means no upper bound."""
    raw = parse_qs(query or "").get("before", [""])[0]
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def parse_limit(query: str, default: int = 100, maximum: int = 500) -> int:
    """Parse ``?limit=<n>``: default 100, clamped to ``maximum``."""
    raw = parse_qs(query or "").get("limit", [""])[0]
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return default
    return min(value, maximum)


def api_tmux_payload(service, query: str = "") -> tuple[int, dict]:
    """Build the ``/api/tmux`` response for a query string: ``(status, body)``.

    Without query parameters the service document is returned untouched. With
    ``light``, ``attention`` or ``host`` the panes are filtered (AND), empty
    windows/sessions/hosts are pruned, the global ``counts`` stay as they are
    and the normalized ``filter`` echo is added. Invalid parameters return a
    400 error body with ``error``, ``param`` and ``accepted``.
    """
    document = service.document()
    known_hosts = [host.get("host")
                   for host in document.get("hosts", []) or []
                   if isinstance(host, dict)
                   and isinstance(host.get("host"), str)]
    criteria, error = parse_tmux_filter(query, known_hosts)
    if error is not None:
        return 400, error
    if criteria is None:
        return 200, document
    filtered = filter_document(
        document,
        light=criteria.get("light"),
        attention=bool(criteria.get("attention")),
        host=criteria.get("host"),
        prune_hosts=True, recount=False)
    return 200, {**filtered, "filter": criteria}


def activity_payload(service, query: str = "", now: float | None = None) -> dict:
    """Build the activity document from a service's store (read-only)."""
    moment = time.time() if now is None else float(now)
    store = getattr(service, "store", service)
    cfg = getattr(service, "config", None)
    feed_hours = float(getattr(cfg, "tmux_feed_hours", 24) or 24)
    history_days = float(getattr(cfg, "tmux_history_days", 7) or 7)
    since = parse_since(query)
    before = parse_before(query)
    limit = parse_limit(query)
    qs = parse_qs(query or "")
    attention_flag = ((qs.get("attention") or [""])[0].strip().lower()
                      in ("1", "true", "yes", "on"))

    def _csv(name: str) -> list[str]:
        raw = (qs.get(name) or [""])[0]
        return [part.strip() for part in raw.split(",") if part.strip()]

    hide_cats = _csv("hide_cats")
    hide_labels = _csv("hide_labels")
    only_label = (qs.get("only_label") or [""])[0].strip() or None
    hide_hosts = _csv("hide_hosts")
    only_host = (qs.get("only_host") or [""])[0].strip() or None
    kinds = _csv("kinds") or None
    rows: list[tuple[float, str, str, str]] = []
    feed_rows: list = []
    views = []
    if hasattr(store, "load_views") and hasattr(store, "load_history"):
        _, views = store.load_views()
        # Stored views rebuild attention from the saved light only (no
        # typing): the live one from the service wins, so "now" sees typing
        # and the attention filter works.
        live = (service.live_attention()
                if hasattr(service, "live_attention") else {})
        for view in views:
            if view.raw.key in live:
                view.attention = live[view.raw.key]
        retention = max(history_days * 86400.0, feed_hours * 3600.0)
        lower = moment - retention
        if since is not None:
            lower = min(lower, float(since) - 6 * 3600.0)
        rows = store.load_history(lower)
        if hasattr(store, "load_feed"):
            feed_rows = store.load_feed(since=lower)
    muted = service.muted_keys() if hasattr(service, "muted_keys") else set()
    hide = bool(getattr(cfg, "hide_project_names", False))
    return activity_document(
        rows, views, moment, since=since, muted=muted,
        hide_project_names=hide, feed_rows=feed_rows, before=before,
        limit=limit, feed_hours=feed_hours, history_days=history_days,
        attention=attention_flag, hide_cats=hide_cats,
        hide_labels=hide_labels, only_label=only_label,
        hide_hosts=hide_hosts, only_host=only_host, kinds=kinds)


def _handler_for(service: TmuxService, bind_host: str = "",
                 allowed_hosts=None):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("tmux http: " + fmt, *args)

        def _host_ok(self) -> bool:
            host = bind_host
            if not host:
                try:
                    host = self.server.server_address[0]
                except (AttributeError, IndexError, TypeError):
                    host = ""
            return reject_bad_host(self, host, allowed_hosts)

        def do_GET(self):
            if not self._host_ok():
                return
            path = urlparse(self.path).path
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/tmux")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/tmux":
                self._serve_file(_STATIC_DIR / "tmux.html")
                return
            if path == "/api/tmux":
                status, data = api_tmux_payload(
                    service, urlparse(self.path).query)
                self._serve_json(data, status)
                return
            if path == "/api/tmux/schema":
                self._serve_json(api_schema())
                return
            if path == "/api/tmux/activity":
                self._serve_json(activity_payload(
                    service, urlparse(self.path).query))
                return
            if path == "/api/tmux/pane":
                key = parse_qs(urlparse(self.path).query).get("key", [""])[0]
                self._serve_json(service.pane_tail(key))
                return
            if path == "/health":
                from hub import __version__
                self._serve_json({
                    "status": "healthy",
                    "mode": "tmux-only",
                    "version": __version__,
                })
                return
            self.send_error(404)

        def do_POST(self):
            if not self._host_ok():
                return
            path = urlparse(self.path).path
            if path not in WRITE_PATHS:
                self.send_error(404)
                return
            body = read_request_body(self.headers, self.rfile)
            status, data = check_write_request(self.headers, body)
            if status == 200:
                status, data = handle_write(service, path, data)
            self._serve_write_json(status, data)

        def _serve_write_json(self, status: int, data: dict) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type",
                             "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _serve_file(self, file_path: Path) -> None:
            try:
                data = file_path.read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _serve_json(self, data, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(host: str, port: int, config) -> None:
    """Run the tmux-only HTTP server until Ctrl+C or SIGTERM."""
    service = TmuxService(config)
    allowed_hosts = list(
        getattr(config, "dashboard_allowed_hosts", None) or [])
    server = http.server.ThreadingHTTPServer(
        (host, port), _handler_for(service, host, allowed_hosts))
    service.start()
    previous: dict[int, object] = {}

    def _request_stop(signum=None, frame=None):
        threading.Thread(target=server.shutdown, daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, _request_stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        service.stop()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
