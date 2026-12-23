"""Tmux-only HTTP server: the /tmux page and its small JSON API."""
from __future__ import annotations

import http.server
import json
import signal
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from hub.log import get
from hub.tmux.service import TmuxService

log = get("tmux.http")

_STATIC_DIR = Path(__file__).parent.parent / "dashboard" / "static"


def _handler_for(service: TmuxService):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("tmux http: " + fmt, *args)

        def do_GET(self):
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
                self._serve_json(service.document())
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

        def _serve_json(self, data) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(host: str, port: int, config) -> None:
    """Run the tmux-only HTTP server until Ctrl+C or SIGTERM."""
    service = TmuxService(config)
    server = http.server.ThreadingHTTPServer(
        (host, port), _handler_for(service))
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
