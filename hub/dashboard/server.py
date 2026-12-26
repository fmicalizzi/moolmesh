"""Dashboard HTTP server with SSE support."""

from __future__ import annotations

import collections
import http.server
import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from hub.adapters.codex_adapter import is_dir_extra
from hub.cache.event_store import EventStore
from hub.http_guard import reject_bad_host

# Stale-data banner injected before </body> on every dashboard page (#76).
# Polls /api/freshness; shown only when the data is stale. UI text in Spanish.
FRESHNESS_BANNER = rb"""<div id="mm-freshness-banner" role="alert" style="display:none;position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:8px 16px;background:#7a1f1f;color:#fff;font:13px/1.4 system-ui,sans-serif;text-align:center"></div>
<script>
(function(){
  var REASONS = {
    git_sync_old: "el \u00faltimo sync de git es viejo",
    github_sync_old: "el \u00faltimo sync con la API de GitHub es viejo",
    watcher_degraded: "un watcher est\u00e1 ca\u00eddo o trabado",
    daemon_not_running: "el daemon no corre"
  };
  function age(s){ if(s==null) return "?"; if(s>=86400) return Math.floor(s/86400)+"d";
    if(s>=3600) return Math.floor(s/3600)+"h"; if(s>=60) return Math.floor(s/60)+"m"; return s+"s"; }
  function check(){
    fetch("/api/freshness").then(function(r){ return r.json(); }).then(function(f){
      var el = document.getElementById("mm-freshness-banner");
      if(!el) return;
      if(!f.stale){ el.style.display = "none"; return; }
      var why = (f.stale_reasons || []).map(function(r){ return REASONS[r] || r; }).join("; ");
      var extra = f.repos_stale ? " \u00b7 repos sin sync reciente: " + f.repos_stale : "";
      el.textContent = "\u26a0 Datos no actuales: " + why + " (dato m\u00e1s reciente: hace " + age(f.data_age_seconds) + ")" + extra;
      el.style.display = "block";
    }).catch(function(){});
  }
  check(); setInterval(check, 60000);
})();
</script>
"""


_log = logging.getLogger("hub.dashboard")

class DashboardStartError(RuntimeError):
    """The dashboard did not start; callers should exit non-zero (#55)."""


class AlreadyRunningError(DashboardStartError):
    """A healthy MoolMesh already owns the configured port."""


class PortUnavailableError(DashboardStartError):
    """No usable port: the fixed port is taken, or retries were exhausted."""


class SessionTracker:
    """Tracks per-project, per-session live analytics from events."""

    def __init__(self):
        self._lock = threading.Lock()
        # project_key -> session stats
        self.projects: dict[str, dict] = {}
        # tool usage histogram
        self.tool_counts: dict[str, int] = {}
        # per-provider token totals
        self.provider_tokens: dict[str, dict[str, int]] = {}
        # timeline: list of (timestamp_epoch, provider, event_type)
        self.timeline: list[tuple[float, str, str]] = []

    def track(self, event_dict: dict) -> None:
        with self._lock:
            provider = event_dict.get("provider", "")
            project = event_dict.get("project", "unknown")
            session_id = event_dict.get("session_id", "")
            cwd = event_dict.get("cwd", "")
            event_type = event_dict.get("event_type", "")
            ts = event_dict.get("timestamp", "")
            model = event_dict.get("model")
            tokens = event_dict.get("tokens")

            key = f"{provider}:{project}"
            if key not in self.projects:
                self.projects[key] = {
                    "provider": provider,
                    "project": project,
                    "cwd": cwd,
                    "sessions": set(),
                    "events": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "tool_calls": 0,
                    "models": set(),
                    "last_event": "",
                    "last_event_type": "",
                    "first_seen": ts,
                }

            p = self.projects[key]
            p["events"] += 1
            p["last_event"] = ts
            p["last_event_type"] = event_type
            if cwd:
                p["cwd"] = cwd
            if session_id:
                p["sessions"].add(session_id)
            if model:
                p["models"].add(model)
            if tokens:
                p["input_tokens"] += tokens.get("input", 0)
                p["output_tokens"] += tokens.get("output", 0)

            # Tools
            tool = event_dict.get("tool_name")
            # Count calls, not directories: skip Codex/Pi per-directory extras
            # (#48; explicit ``dir_extra`` marker since #122).
            if tool and not is_dir_extra(event_dict):
                p["tool_calls"] += 1
                self.tool_counts[tool] = self.tool_counts.get(tool, 0) + 1

            # Provider tokens
            if provider not in self.provider_tokens:
                self.provider_tokens[provider] = {"input": 0, "output": 0}
            if tokens:
                self.provider_tokens[provider]["input"] += tokens.get("input", 0)
                self.provider_tokens[provider]["output"] += tokens.get("output", 0)

            # Timeline (keep last 200)
            try:
                from datetime import datetime
                epoch = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
            except (ValueError, TypeError, AttributeError):
                epoch = time.time()
            self.timeline.append((epoch, provider, event_type))
            if len(self.timeline) > 200:
                self.timeline = self.timeline[-200:]

    def get_projects(self) -> list[dict]:
        with self._lock:
            result = []
            for key, p in self.projects.items():
                result.append({
                    "provider": p["provider"],
                    "project": p["project"],
                    "cwd": p["cwd"],
                    "sessions": len(p["sessions"]),
                    "events": p["events"],
                    "input_tokens": p["input_tokens"],
                    "output_tokens": p["output_tokens"],
                    "tool_calls": p["tool_calls"],
                    "models": sorted(p["models"]),
                    "last_event": p["last_event"],
                    "last_event_type": p["last_event_type"],
                })
            # Sort by last_event descending (most recent first)
            result.sort(key=lambda x: x["last_event"], reverse=True)
            return result

    def get_tool_stats(self) -> list[dict]:
        with self._lock:
            items = sorted(self.tool_counts.items(), key=lambda x: x[1], reverse=True)
            return [{"name": k, "count": v} for k, v in items[:20]]

    def get_provider_tokens(self) -> dict:
        with self._lock:
            return dict(self.provider_tokens)

    def get_timeline(self) -> list[dict]:
        with self._lock:
            return [
                {"t": t, "provider": p, "type": et}
                for t, p, et in self.timeline[-100:]
            ]


class DashboardServer:
    """Orchestrates harvesters and HTTP server."""

    MAX_RECENT = 500
    # How often the supervisor checks that every watcher thread is alive (#65).
    SUPERVISOR_INTERVAL = 5.0

    def __init__(
        self,
        host: str = "localhost",
        port: int = 5200,
        project_filter: str | None = None,
        providers: list[str] | None = None,
        fixed_port: bool = False,
        harvest: bool = True,
    ):
        self.host = host
        self.port = port
        self.fixed_port = fixed_port
        self._start_time = time.monotonic()

        # Shared SSE buffer — harvesters push here, SSE handler reads
        # deque is thread-safe in CPython (GIL), O(1) append, auto-discards oldest
        self.sse_buffer: collections.deque = collections.deque(maxlen=1000)
        self._sse_lock = threading.Lock()
        self.sse_clients: list[collections.deque] = []
        self.project_filter = project_filter
        # Watcher supervisor (#65): restarts a provider thread that died.
        self._supervisor_stop = threading.Event()
        self._supervisor_thread: threading.Thread | None = None

        # Stats
        self.stats = {
            "total_events": 0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "tool_calls": 0,
            "active_providers": set(),
        }
        self.tracker = SessionTracker()
        self.event_store = EventStore()

        from hub.config import (github_only_enabled, load_config,
                                no_harvest_enabled)
        config = load_config()
        self.config = config
        # No-harvest mode: serve screens and API from stored data only.
        self.harvest = bool(harvest) and not no_harvest_enabled(config)
        # Determine which providers to harvest. In explicit GitHub-only mode
        # (container, E20 change 7) no local agent watcher starts, so /health
        # is healthy without ~/.claude, ~/.codex, etc.
        active: set[str] = set()
        if self.harvest and not github_only_enabled(config):
            active = set(providers) if providers else {
                "claude", "codex", "qwen", "opencode", "cursor", "pi", "antigravity"
            }

        # Harvesters — write directly to SQLite, push to sse_buffer
        self.watchers: list = []
        if "claude" in active:
            from hub.watchers.claude_watcher import ClaudeWatcher
            self.claude_watcher = ClaudeWatcher(
                self.event_store, self.sse_buffer, project_filter
            )
            self.watchers.append(("Claude Code", self.claude_watcher))
        if "codex" in active:
            from hub.watchers.codex_watcher import CodexWatcher
            self.codex_watcher = CodexWatcher(self.event_store, self.sse_buffer)
            self.watchers.append(("Codex (GPT-5.x)", self.codex_watcher))
        if "qwen" in active:
            from hub.watchers.qwen_watcher import QwenWatcher
            self.qwen_watcher = QwenWatcher(
                self.event_store, self.sse_buffer, project_filter
            )
            self.watchers.append(("Qwen CLI", self.qwen_watcher))
        if "opencode" in active:
            from hub.watchers.opencode_watcher import OpenCodeWatcher
            self.opencode_watcher = OpenCodeWatcher(self.event_store, self.sse_buffer)
            self.watchers.append(("OpenCode", self.opencode_watcher))
        if "cursor" in active:
            from hub.watchers.cursor_watcher import CursorWatcher
            self.cursor_watcher = CursorWatcher(self.event_store, self.sse_buffer)
            self.watchers.append(("Cursor", self.cursor_watcher))
        if "pi" in active:
            from hub.watchers.pi_watcher import PiWatcher
            self.pi_watcher = PiWatcher(self.event_store, self.sse_buffer)
            self.watchers.append(("Pi", self.pi_watcher))
        if "antigravity" in active:
            from hub.watchers.antigravity_watcher import AntigravityWatcher
            self.antigravity_watcher = AntigravityWatcher(
                self.event_store, self.sse_buffer, project_filter
            )
            self.watchers.append(("Antigravity", self.antigravity_watcher))

        # GitHarvester — runs in background for registered repos
        self.git_store: GitStore | None = None
        self.git_harvester: Any | None = None
        self.github_harvester: Any | None = None
        self.github_sse_buffer: collections.deque = collections.deque(maxlen=500)
        self.github_client: Any | None = None
        self.digest_engine: Any | None = None
        self.ollama_client: Any | None = None
        self.tmux_service: Any | None = None
        if config.tmux_enabled:
            from hub.tmux.service import TmuxService
            self.tmux_service = TmuxService(config)
        if config.repos:
            from hub.cache.git_store import GitStore
            self.git_store = GitStore()
            # config.toml owns each repo's kind (#93); mirror it onto github.db
            # so the harvesters and the read side see a hand-edited change.
            try:
                self.git_store.sync_repo_kinds(config.repos)
            except sqlite3.Error:
                from hub.log import get as get_logger
                get_logger("Dashboard").warning(
                    "No se pudo sincronizar kind de repos", exc_info=True)
            from hub.harvesters.git_harvester import GitHarvester
            if self.harvest:
                self.git_harvester = GitHarvester(self.git_store, self.sse_buffer)
                # GitHub API harvester (requires token)
                from hub.config import get_github_token, get_github_tokens
                token = get_github_token(config)
                owner_tokens = get_github_tokens(config)
                if token or owner_tokens:
                    from hub.integrations.github_client import GitHubClient
                    from hub.harvesters.github_harvester import GitHubHarvester
                    self.github_client = GitHubClient(
                        token, owner_tokens=owner_tokens,
                        min_remaining=getattr(config, "github_min_remaining", 0))
                    self.github_harvester = GitHubHarvester(
                        self.git_store, self.github_client, self.github_sse_buffer
                    )

            # Digest engine + LLM client (optional)
            from hub.integrations import create_llm_client
            llm_api_key = self._resolve_llm_key(config)
            llm_client = create_llm_client(
                provider=config.llm_provider,
                api_url=config.llm_api_url,
                model=config.llm_model,
                api_key=llm_api_key,
            )
            self.ollama_client = llm_client

            from hub.digests.engine import DigestEngine
            self.digest_engine = DigestEngine(self.git_store, llm_client)

        # WorkspaceWatcher — filesystem path-touches (issue #21, strictly opt-in).
        # Writes to workspace.db only; never imports EventStore / the SSE hot path.
        # The watcher starts only when folder monitoring is BOTH explicitly enabled
        # (config.filesystem_monitoring, #27 — an apagable layer) AND at least one
        # root is marked. Gating ONLY folder monitoring: agents + GitHub + the
        # portfolio (incl. the outcome layer) stay ON regardless of this flag.
        #
        # WorkspaceAttributor — scheduled session→workspace attribution + portfolio
        # refresh (issue #39). Gated by its OWN flag (config.auto_attribution),
        # independent of folder monitoring. Reads events.db mode=ro only.
        #
        # Both share ONE WorkspaceStore (one lock, one connection), created only
        # when at least one of them is enabled.
        self.workspace_store: Any | None = None
        self.workspace_watcher: Any | None = None
        self.workspace_attributor: Any | None = None
        want_watcher = bool(self.harvest and config.filesystem_monitoring
                            and config.workspace_roots)
        want_attributor = bool(self.harvest and config.auto_attribution)
        if want_watcher or want_attributor:
            from hub.cache.workspace_store import WorkspaceStore
            self.workspace_store = WorkspaceStore()
        if want_watcher:
            from hub.watchers.workspace_watcher import WorkspaceWatcher
            self.workspace_watcher = WorkspaceWatcher(
                self.workspace_store, config.workspace_roots
            )
        if want_attributor:
            from hub.watchers.workspace_attributor import WorkspaceAttributor
            self.workspace_attributor = WorkspaceAttributor(
                self.workspace_store, self.event_store.db_path
            )

        # Load persisted events into tracker for stats
        stored = self.event_store.load_recent(500)
        if stored:
            for ev in stored:
                self.tracker.track(ev)
                self.stats["total_events"] += 1
                self.stats["active_providers"].add(ev.get("provider", ""))
                t = ev.get("tokens")
                if t:
                    self.stats["total_input_tokens"] += t.get("input", 0)
                    self.stats["total_output_tokens"] += t.get("output", 0)
                if ev.get("tool_name"):
                    self.stats["tool_calls"] += 1

    @staticmethod
    def _resolve_llm_key(config) -> str:
        """Resuelve API key: config > LLM_API_KEY > provider-specific env.

        ``[llm] api_key`` accepts ``file:``/``env:`` and every environment
        variable follows the ``<NAME>_FILE`` convention (E20 change 7).
        """
        from hub.secrets import env_secret, resolve_secret
        if config.llm_api_key:
            key = resolve_secret(config.llm_api_key)
            if key:
                return key
        if key := env_secret("LLM_API_KEY"):
            return key
        provider_env = {
            "openrouter": "OPENROUTER_API_KEY",
            "openai": "OPENAI_API_KEY",
            "together": "TOGETHER_API_KEY",
            "groq": "GROQ_API_KEY",
            "ollama": "OLLAMA_API_KEY",
        }
        env_name = provider_env.get(config.llm_provider, "")
        if env_name:
            return env_secret(env_name)
        return ""

    def start(self) -> None:
        """Start harvesters and HTTP server; block until shutdown.

        Returns normally after a graceful stop (Ctrl+C; ``mool daemon start``
        also turns SIGTERM into the same path), which is exit code 0 for the
        CLI. Raises ``DashboardStartError`` (after printing the human-readable
        reason) when the dashboard could not start, so callers can exit
        non-zero and supervisors can react (#55):

        - ``AlreadyRunningError``: the port already serves a healthy MoolMesh.
        - ``PortUnavailableError``: a fixed port is taken, or every retry failed.

        ``fixed_port=True`` (explicit ``--port``, supervised or foreground
        runs) makes exactly one bind attempt. Otherwise up to 10 ports are
        tried — interactive ``mool dashboard`` without ``--port`` — and
        ``self.port`` ends up at the one that worked.

        Each harvester reads its live window from the last SQLite offset (or 0
        for new files) and, after an outage, catches up on files missed while
        the daemon was down (#45). Older history is ``mool backfill``'s job.
        """
        # Ensure logging is initialized (idempotent if already called from CLI)
        from hub.log import setup
        setup()

        from hub import __version__
        print()
        print("               ██")
        print("             ██▓▓██")
        print("           ██▓▓▓▓▓▓██")
        print("         ██▓▓▓▓▓▓▓▓▓▓██")
        print("       ██▓▓▓▓▓▓▓▓▓▓▓▓▓▓██")
        print("       ██████████████████")
        print("         M O O L M E S H")
        print()
        print("    congregating scattered signals")
        print("    into shared understanding")
        print(f"    v{__version__}")
        print()

        if self.harvest:
            for name, watcher in self.watchers:
                watcher.start()
                # Give harvester a moment to do initial scan
                time.sleep(0.1)
                print(f"  {name}: watching {watcher.watched_count} files")

            # Watcher supervisor (#65): a dead provider thread is restarted and
            # logged instead of leaving that provider silently unharvested.
            self._supervisor_stop.clear()
            self._supervisor_thread = threading.Thread(
                target=self._supervise_watchers, name="WatcherSupervisor",
                daemon=True,
            )
            self._supervisor_thread.start()

            # Start GitHarvester if configured
            if self.git_harvester:
                self.git_harvester.start()
                print(f"  GitHarvester: monitoring {len(self.git_store.list_repos())} repos")
            # Start GitHubHarvester if configured
            if self.github_harvester:
                self.github_harvester.start()
                print("  GitHubHarvester: polling GitHub API (token ✓)")
            # Start WorkspaceWatcher if roots are marked (opt-in, issue #21)
            if self.workspace_watcher:
                self.workspace_watcher.start()
                print(f"  WorkspaceWatcher: observing {self.workspace_watcher.watched_count} marked root(s)")
            # Start WorkspaceAttributor (issue #39) — first pass after a short delay.
            if self.workspace_attributor:
                self.workspace_attributor.start()
                print(
                    "  WorkspaceAttributor: attributing sessions → workspaces every "
                    f"{int(self.workspace_attributor._interval)}s "
                    f"(first pass in {int(self.workspace_attributor._initial_delay)}s)"
                )

            if self.tmux_service:
                self.tmux_service.start()
        else:
            print("  No harvest: serving stored screens and API only")

        # Start SSE broadcaster (reads from sse_buffer, pushes to clients)
        threading.Thread(target=self._broadcast_sse, daemon=True).start()

        # Start HTTP server (blocking) — detect existing instance or auto-increment
        handler = self._make_handler()
        server = self._bind_http_server(handler)
        print("  Press Ctrl+C to stop\n")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down...")
            self._shutdown(server)

    def _bind_http_server(self, handler) -> http.server.ThreadingHTTPServer:
        """Bind the HTTP listener, honoring ``fixed_port``.

        On success prints and returns the bound server with ``self.port`` set
        to the port actually used. Raises ``AlreadyRunningError`` when the
        port answers as a healthy MoolMesh, and ``PortUnavailableError`` when
        a fixed port is taken or every auto-increment retry is exhausted.
        """
        attempts = 1 if self.fixed_port else 10
        first_port = self.port
        for attempt in range(attempts):
            try:
                server = http.server.ThreadingHTTPServer((self.host, self.port), handler)
            except OSError:
                if attempt == 0:
                    if self._moolmesh_answers_on(self.port):
                        print(f"\n  MoolMesh is already running on port {self.port}")
                        print(f"  Dashboard → http://{self.host}:{self.port}")
                        print("  Use 'mool daemon stop' to stop it, or --port to use a different port.\n")
                        raise AlreadyRunningError(
                            f"MoolMesh is already running on port {self.port}"
                        )
                    if self.fixed_port:
                        print(f"\n  Port {self.port} is in use by another process")
                        print("  and this port is fixed (--port, supervised or foreground run):")
                        print("  not trying another port.\n")
                        raise PortUnavailableError(
                            f"port {self.port} is in use by another process"
                        )
                    print(f"\n  Port {self.port} in use, trying next...")
                self.port += 1
                continue
            print(f"\n  Dashboard → http://{self.host}:{self.port}")
            return server
        print("\n  Could not find an available port. Exiting.\n")
        raise PortUnavailableError(
            f"no available port in {first_port}-{first_port + attempts - 1}"
        )

    def _moolmesh_answers_on(self, port: int) -> bool:
        """True when ``port`` answers /health as a MoolMesh (healthy or degraded).

        ``degraded`` (a watcher died or stalled, #65) still means the port is
        owned by a running MoolMesh: starting a second daemon there must keep
        raising ``AlreadyRunningError`` instead of auto-incrementing.
        """
        import http.client
        try:
            import json as _json
            from urllib.request import urlopen
            with urlopen(f"http://{self.host}:{port}/health", timeout=2) as resp:
                health = _json.loads(resp.read())
            return health.get("status") in ("healthy", "degraded")
        except (OSError, ValueError, http.client.HTTPException):
            return False

    def _supervise_watchers(self) -> None:
        """Restart provider watcher threads that died unexpectedly (#65).

        The loop guards already make deaths unlikely; if one still happens
        (a BaseException, or a bug in the guard itself), the provider would be
        silently unharvested forever. The supervisor notices, records the
        death on the watcher (surfaced by /health as ThreadDied), logs it and
        starts a fresh thread.
        """
        import logging
        log = logging.getLogger("hub.supervisor")
        while not self._supervisor_stop.wait(self.SUPERVISOR_INTERVAL):
            for label, watcher in self.watchers:
                if not watcher.running or watcher.alive:
                    continue
                try:
                    watcher.note_thread_death()
                    watcher.start()
                    log.warning("%s watcher thread died; restarted it", label)
                except Exception:
                    log.error("could not restart the %s watcher", label, exc_info=True)

    def watchers_health(self) -> tuple[dict[str, dict], bool]:
        """Per-provider watcher snapshots + overall degraded flag (#65).

        A running watcher is unhealthy when its thread is dead or when it has
        not completed a cycle for more than ``HEALTH_STALL_FACTOR`` rescan
        intervals. Additive to /health: when every watcher is fine the overall
        status stays "healthy".
        """
        try:
            from hub.config import load_config
            hide = bool(load_config().hide_project_names)
        except Exception:
            hide = False
        snapshots: dict[str, dict] = {}
        degraded = False
        for _label, watcher in self.watchers:
            snapshot = watcher.status_snapshot(hide_project_names=hide)
            snapshots[watcher.provider_name] = snapshot
            if snapshot["running"] and (snapshot["stalled"] or not snapshot["alive"]):
                degraded = True
        return snapshots, degraded

    def freshness(self) -> dict:
        """Data freshness for the dashboard banner (#76).

        This process IS the daemon, so ``daemon_running`` is true; the banner
        is for the other case — alive, but the sync is old or a watcher is
        dead or stalled (as /health reports it).
        """
        from hub.cache.event_store import DEFAULT_DB_PATH as events_default
        from hub.cache.git_store import GitStore
        from hub.freshness import compute_freshness
        events_db = getattr(self.event_store, "db_path", None) or events_default
        git_store = getattr(self, "git_store", None)
        github_db = getattr(git_store, "db_path", None) or GitStore.DEFAULT_DB_PATH
        result = compute_freshness(events_db, github_db, running=True)
        _watchers, degraded = self.watchers_health()
        if degraded:
            result["stale"] = True
            result["stale_reasons"] = [*result["stale_reasons"], "watcher_degraded"]
        result["watchers_degraded"] = degraded
        return result

    def _shutdown(self, server) -> None:
        """Stop every background thread, then close the stores they write to."""
        self._supervisor_stop.set()
        if self._supervisor_thread:
            self._supervisor_thread.join(timeout=5)
        for _, watcher in self.watchers:
            watcher.stop()
        if self.git_harvester:
            self.git_harvester.stop()
        if self.github_harvester:
            self.github_harvester.stop()
        # Stop (bounded join) before any store closes, so an in-flight
        # filesystem scan is not cut mid-write (#44).
        joined = True
        if self.workspace_watcher:
            joined = self.workspace_watcher.stop() is not False and joined
        if self.workspace_attributor:
            joined = self.workspace_attributor.stop() is not False and joined
        # Close workspace_store only once both writers joined (#49): closing it
        # under a thread still running after a join timeout is worse than
        # leaving it open for process exit to reclaim.
        if self.workspace_store:
            if joined:
                self.workspace_store.close()
            else:
                _log.warning(
                    "workspace threads did not stop in time; "
                    "leaving workspace_store open")
        if getattr(self, "tmux_service", None):
            self.tmux_service.stop()
        if self.git_store:
            self.git_store.close()
        self.event_store.close()
        server.shutdown()

    def _broadcast_sse(self) -> None:
        """Read events from sse_buffer and broadcast to connected SSE clients.

        Also updates in-memory stats and tracker. Consumes events from the
        deque via popleft() — same pattern as SSE client handlers.
        """
        while True:
            drained = False
            while self.sse_buffer:
                try:
                    event_dict = self.sse_buffer.popleft()
                except IndexError:
                    break
                drained = True

                # Update stats
                self.stats["total_events"] += 1
                self.stats["active_providers"].add(event_dict.get("provider", ""))
                t = event_dict.get("tokens")
                if t:
                    self.stats["total_input_tokens"] += t.get("input", 0)
                    self.stats["total_output_tokens"] += t.get("output", 0)
                if event_dict.get("tool_name"):
                    self.stats["tool_calls"] += 1

                # Track session analytics
                self.tracker.track(event_dict)

                # Broadcast to SSE clients
                with self._sse_lock:
                    for client_buf in self.sse_clients:
                        client_buf.append(event_dict)

            if not drained:
                time.sleep(0.5)

    def register_sse_client(self) -> collections.deque:
        client_buf: collections.deque = collections.deque(maxlen=200)
        with self._sse_lock:
            self.sse_clients.append(client_buf)
        return client_buf

    def unregister_sse_client(self, client_buf: collections.deque) -> None:
        with self._sse_lock:
            if client_buf in self.sse_clients:
                self.sse_clients.remove(client_buf)

    def get_stats_dict(self) -> dict:
        total_watched = sum(w.watched_count for _, w in self.watchers)
        return {
            "total_events": self.stats["total_events"],
            "total_input_tokens": self.stats["total_input_tokens"],
            "total_output_tokens": self.stats["total_output_tokens"],
            "tool_calls": self.stats["tool_calls"],
            "active_providers": list(self.stats["active_providers"]),
            "sse_clients": len(self.sse_clients),
            "watched_files": total_watched,
        }

    def _make_handler(self) -> type:
        server_ref = self
        static_dir = Path(__file__).parent / "static"
        cfg = getattr(server_ref, "config", None)
        if cfg is None:
            try:
                from hub.config import load_config
                cfg = load_config()
            except Exception:  # noqa: BLE001 — bare test servers keep working
                cfg = None
        allowed_hosts = [
            h for h in (getattr(cfg, "dashboard_allowed_hosts", None) or [])
            if isinstance(h, str)
        ]

        class Handler(http.server.BaseHTTPRequestHandler):
            def _host_ok(self) -> bool:
                host = getattr(server_ref, "host", "") or ""
                if not host:
                    try:
                        host = self.server.server_address[0]
                    except (AttributeError, IndexError, TypeError):
                        host = ""
                return reject_bad_host(self, host, allowed_hosts)

            @staticmethod
            def _parse_int(params, key, default=0):
                try:
                    return int(params.get(key, [default])[0])
                except (ValueError, TypeError):
                    return default

            def do_GET(self):
                if not self._host_ok():
                    return
                match self.path:
                    case "/":
                        self._serve_file(static_dir / "dashboard.html", "text/html")
                    case "/analytics":
                        self._serve_file(static_dir / "analytics.html", "text/html")
                    case _ if self.path.startswith("/api/events"):
                        self._serve_sse()
                    case "/api/recent":
                        # Read directly from SQLite — always consistent
                        # Returns {events, max_id} for snapshot+stream pattern
                        recent = server_ref.event_store.load_recent(500)
                        max_id = server_ref.event_store.get_max_id()
                        self._serve_json({"events": recent, "max_id": max_id})
                    case "/api/stats":
                        self._serve_json(server_ref.get_stats_dict())
                    case "/api/sessions":
                        self._serve_json(server_ref.event_store.get_project_summary())
                    case "/api/tools":
                        self._serve_json(server_ref.tracker.get_tool_stats())
                    case "/api/provider-tokens":
                        self._serve_json(server_ref.tracker.get_provider_tokens())
                    case "/api/timeline":
                        self._serve_json(server_ref.tracker.get_timeline())
                    case "/api/db-stats":
                        self._serve_json(server_ref.event_store.stats_summary())
                    case _ if self.path.startswith("/api/history"):
                        self._serve_history()
                    case _ if self.path.startswith("/api/analytics"):
                        self._serve_analytics()
                    case "/api/generate-reports":
                        self._serve_json_status(
                            405, {"ok": False,
                                  "error": "método no permitido; usar POST"},
                            {"Allow": "POST"})
                    case "/api/report-status":
                        self._serve_json(getattr(server_ref, '_last_report', {"status": "idle"}))
                    # --- tmux observer (only when [tmux] enabled) ---
                    case "/tmux":
                        if server_ref.tmux_service is None:
                            self.send_error(404)
                        else:
                            self._serve_file(static_dir / "tmux.html", "text/html")
                    case _ if (self.path == "/api/tmux"
                               or self.path.startswith("/api/tmux?")):
                        if server_ref.tmux_service is None:
                            self.send_error(404)
                        else:
                            from urllib.parse import urlparse
                            from hub.tmux.http import api_tmux_payload
                            status, data = api_tmux_payload(
                                server_ref.tmux_service,
                                urlparse(self.path).query)
                            self._serve_json_status(status, data)
                    case _ if (self.path == "/api/tmux/schema"
                               or self.path.startswith("/api/tmux/schema?")):
                        if server_ref.tmux_service is None:
                            self.send_error(404)
                        else:
                            from hub.tmux.schema import api_schema
                            self._serve_json(api_schema())
                    case _ if self.path.startswith("/api/tmux/activity"):
                        if server_ref.tmux_service is None:
                            self.send_error(404)
                        else:
                            from urllib.parse import urlparse
                            from hub.tmux.http import activity_payload
                            self._serve_json(activity_payload(
                                server_ref.tmux_service,
                                urlparse(self.path).query))
                    case _ if self.path.startswith("/api/tmux/pane"):
                        if server_ref.tmux_service is None:
                            self.send_error(404)
                        else:
                            from urllib.parse import parse_qs, urlparse
                            qs = parse_qs(urlparse(self.path).query)
                            key = qs.get("key", [""])[0]
                            self._serve_json(server_ref.tmux_service.pane_tail(key))
                    # --- Pantallas nuevas ---
                    case "/projects":
                        self._serve_file(static_dir / "projects.html", "text/html")
                    case "/timeline":
                        self._serve_file(static_dir / "timeline.html", "text/html")
                    case "/portfolio":
                        self._serve_file(static_dir / "portfolio.html", "text/html")
                    case _ if (self.path == "/coordination"
                               or self.path.startswith("/coordination?")):
                        self._serve_file(static_dir / "coordination.html", "text/html")
                    # --- API: Coordination (read-only, E19/E20) ---
                    case _ if (self.path == "/api/coordination"
                               or self.path.startswith("/api/coordination?")):
                        from urllib.parse import urlparse
                        from hub.dashboard.coordination import coordination_payload
                        from hub.mcp_server import GITHUB_DB
                        status, data = coordination_payload(
                            GITHUB_DB, urlparse(self.path).query)
                        self._serve_json_status(status, data)
                    case _ if self.path.startswith("/api/coordination/"):
                        from urllib.parse import urlparse
                        from hub.dashboard.coordination import (
                            SECTION_KEYS,
                            coordination_payload,
                        )
                        from hub.mcp_server import GITHUB_DB
                        parsed = urlparse(self.path)
                        name = parsed.path[len("/api/coordination/"):]
                        if name == "overview":
                            section = None
                        elif name in SECTION_KEYS:
                            section = name
                        else:
                            self.send_error(404)
                            return
                        status, data = coordination_payload(
                            GITHUB_DB, parsed.query, section=section)
                        self._serve_json_status(status, data)
                    # --- API: Workspace portfolio (issue #22, read-on-load) ---
                    # Reads workspace.db via the MCP helpers (guarded on absence,
                    # hide_project_names masking applied). No SSE, no events.db.
                    case "/api/workspace/portfolio":
                        from hub.mcp_server import WORKSPACE_DB, _get_portfolio
                        self._serve_json(_get_portfolio(WORKSPACE_DB))
                    case "/api/workspace/portfolio/grouped":
                        from hub.mcp_server import (
                            WORKSPACE_DB,
                            _get_portfolio_grouped,
                        )
                        self._serve_json(_get_portfolio_grouped(WORKSPACE_DB))
                    case _ if self.path.startswith("/api/workspace/portfolio/production"):
                        from urllib.parse import urlparse, parse_qs
                        from hub.mcp_server import (
                            EVENTS_DB,
                            WORKSPACE_DB,
                            _get_portfolio_production,
                        )
                        qs = parse_qs(urlparse(self.path).query)
                        try:
                            days = int(qs.get("days", ["30"])[0])
                        except (ValueError, TypeError):
                            days = 30
                        self._serve_json(
                            _get_portfolio_production(EVENTS_DB, WORKSPACE_DB, days)
                        )
                    case "/api/workspace/delivery":
                        from hub.mcp_server import (
                            WORKSPACE_DB,
                            _get_delivery_candidates,
                        )
                        self._serve_json(_get_delivery_candidates(WORKSPACE_DB))
                    case "/api/workspace/monitoring":
                        # Folder-monitoring state (#27) — read-on-load, no SSE.
                        # Exposes whether the filesystem watcher layer is enabled
                        # and how to turn it on (flag + a marked root). Gates ONLY
                        # folder monitoring; agents/GitHub/portfolio are unaffected.
                        from hub.config import load_config
                        _cfg = load_config()
                        _roots = len(_cfg.workspace_roots)
                        # Additive (#39): scheduled-attribution freshness, so a
                        # stale portfolio is visible instead of silent. No
                        # names/paths — only flags, an ISO time and an error TYPE.
                        _attr = server_ref.workspace_attributor
                        self._serve_json({
                            "filesystem_monitoring": bool(_cfg.filesystem_monitoring),
                            "roots_count": _roots,
                            "active": bool(server_ref.workspace_watcher is not None),
                            "auto_attribution": bool(_cfg.auto_attribution),
                            "attribution_active": _attr is not None,
                            "last_attribution_at": (
                                _attr.last_attribution_at if _attr else None
                            ),
                            "last_attribution_error": (
                                _attr.last_attribution_error if _attr else None
                            ),
                            # Additive (#43): the real cycle, so the UI can
                            # flag a stale portfolio (> 2× interval).
                            "attribution_interval_s": (
                                _attr._interval if _attr else None
                            ),
                        })
                    # --- API: Repos ---
                    case "/api/repos":
                        if server_ref.git_store:
                            # Confidential repos (#95) are never listed.
                            from hub.config import exclusions_of, load_config
                            excl = exclusions_of(load_config())
                            self._serve_json([
                                r for r in server_ref.git_store.list_repos()
                                if not excl.matches(r.get("owner"),
                                                    r.get("repo_name"))])
                        else:
                            self._serve_json([])
                    # --- API: GitHub ---
                    case _ if self.path.startswith("/api/github/issues"):
                        self._serve_github_issues()
                    case _ if self.path.startswith("/api/github/prs"):
                        self._serve_github_prs()
                    case _ if self.path.startswith("/api/github/milestones"):
                        self._serve_github_milestones()
                    case _ if self.path.startswith("/api/github/project-board"):
                        self._serve_github_project_board()
                    # --- API: Timeline ---
                    case _ if self.path.startswith("/api/timeline/commits"):
                        self._serve_timeline_commits()
                    case _ if self.path.startswith("/api/timeline/authors"):
                        self._serve_timeline_authors()
                    case _ if self.path.startswith("/api/timeline/hot-files"):
                        self._serve_timeline_hot_files()
                    case _ if self.path.startswith("/api/timeline/digest-history"):
                        self._serve_timeline_digest_history()
                    case _ if self.path.startswith("/api/timeline/digest"):
                        self._serve_timeline_digest()
                    case _ if self.path.startswith("/api/timeline/pending"):
                        self._serve_timeline_pending()
                    case _ if self.path.startswith("/api/timeline/commit-days"):
                        self._serve_timeline_commit_days()
                    case "/api/freshness":
                        self._serve_json(server_ref.freshness())
                    case "/health":
                        from hub import __version__
                        uptime = int(time.monotonic() - server_ref._start_time)
                        # Additive watcher block (#65): "healthy" stays the
                        # normal value; "degraded" means a running watcher is
                        # dead or stalled, so a silent outage is impossible.
                        watchers, degraded = server_ref.watchers_health()
                        self._serve_json({
                            "status": "degraded" if degraded else "healthy",
                            "pid": os.getpid(),
                            "version": __version__,
                            "uptime_seconds": uptime,
                            "events_count": server_ref.stats["total_events"],
                            "watchers": watchers,
                            "mode": ("harvest" if getattr(
                                server_ref, "harvest", True) else "no-harvest"),
                        })
                    case _:
                        self.send_error(404)

            def do_POST(self):
                if not self._host_ok():
                    return
                from urllib.parse import urlparse
                from hub.tmux.http import (WRITE_PATHS, check_write_request,
                                           handle_write, read_request_body)
                path = urlparse(self.path).path
                if path == "/api/generate-reports":
                    body = read_request_body(self.headers, self.rfile)
                    status, data = check_write_request(self.headers, body)
                    if status == 200:
                        status, data = self._generate_reports()
                    self._serve_json_status(status, data)
                    return
                if path not in WRITE_PATHS:
                    self.send_error(404)
                    return
                if server_ref.tmux_service is None:
                    self.send_error(404)
                    return
                body = read_request_body(self.headers, self.rfile)
                status, data = check_write_request(self.headers, body)
                if status == 200:
                    status, data = handle_write(server_ref.tmux_service,
                                                path, data)
                self._serve_json_status(status, data)

            def _serve_file(self, path: Path, content_type: str):
                try:
                    data = path.read_bytes()
                except FileNotFoundError:
                    self.send_error(404)
                    return
                if content_type == "text/html" and b"{{VERSION}}" in data:
                    from hub import __version__
                    data = data.replace(b"{{VERSION}}", __version__.encode())
                if content_type == "text/html" and b"</body>" in data:
                    # Stale-data banner on every page (#76).
                    data = data.replace(b"</body>", FRESHNESS_BANNER + b"</body>", 1)
                self.send_response(200)
                self.send_header("Content-Type", f"{content_type}; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _serve_json_status(self, status: int, data, headers=None):
                body = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _serve_json(self, data):
                self._serve_json_status(200, data)

            def _serve_sse(self):
                if not self._host_ok():
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                # Determine replay point: Last-Event-ID header (browser auto-sends
                # on reconnect) or ?last_id query param (initial connect)
                last_id = 0
                header_id = self.headers.get("Last-Event-ID")
                if header_id:
                    try:
                        last_id = int(header_id)
                    except (ValueError, TypeError):
                        pass
                if not last_id:
                    from urllib.parse import urlparse, parse_qs
                    qs = parse_qs(urlparse(self.path).query)
                    try:
                        last_id = int(qs.get("last_id", [0])[0])
                    except (ValueError, TypeError):
                        pass

                # Send retry interval (ms) so browser reconnects quickly
                self.wfile.write(b"retry: 3000\n\n")
                self.wfile.flush()

                # Replay missed events from SQLite
                if last_id > 0:
                    missed = server_ref.event_store.load_since_id(last_id)
                    for ev in missed:
                        data = json.dumps(ev)
                        self.wfile.write(f"id: {ev['id']}\ndata: {data}\n\n".encode())
                    if missed:
                        self.wfile.flush()

                # Register for live events (after replay to avoid dups)
                client_buf = server_ref.register_sse_client()
                last_keepalive = time.monotonic()
                try:
                    while True:
                        events_sent = False
                        while client_buf:
                            try:
                                event = client_buf.popleft()
                                # Skip events already replayed
                                eid = event.get("id")
                                if eid and last_id and eid <= last_id:
                                    continue
                                data = json.dumps(event)
                                if eid:
                                    self.wfile.write(f"id: {eid}\ndata: {data}\n\n".encode())
                                else:
                                    self.wfile.write(f"data: {data}\n\n".encode())
                                events_sent = True
                            except IndexError:
                                break
                        if events_sent:
                            self.wfile.flush()
                            last_keepalive = time.monotonic()
                        else:
                            now = time.monotonic()
                            if now - last_keepalive >= 20.0:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                                last_keepalive = now
                            time.sleep(0.5)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    server_ref.unregister_sse_client(client_buf)

            def _serve_analytics(self):
                """Handle /api/analytics?period=day|week|full queries."""
                from urllib.parse import urlparse, parse_qs
                from datetime import datetime, timedelta
                parsed = urlparse(self.path)
                params = parse_qs(parsed.query)
                period = params.get("period", ["full"])[0]

                since = None
                # Use naive local time — event timestamps are stored without
                # timezone info, so comparisons must use the same format.
                now = datetime.now()
                if period == "day":
                    since = now.replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")
                elif period == "week":
                    since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")

                result = server_ref.event_store.analytics(since=since)
                result["period"] = period
                self._serve_json(result)

            def _generate_reports(self):
                """Trigger batch report generation in a background thread."""
                import threading
                from pathlib import Path
                from hub.batch_reporter import generate_report

                output_dir = Path.home() / ".moolmesh" / "reports"

                def run():
                    try:
                        results = generate_report(output_dir=output_dir)
                        server_ref._last_report = {
                            "status": "done",
                            "output_dir": str(output_dir),
                            "projects": len([r for r in results if not r.get("skipped")]),
                            "total_files": sum(r.get("files", 0) for r in results),
                            "results": results,
                        }
                    except Exception as e:
                        server_ref._last_report = {"status": "error", "error": str(e)}

                if getattr(server_ref, '_report_running', False):
                    return 200, {"status": "already_running"}

                server_ref._report_running = True
                server_ref._last_report = {"status": "running"}

                def wrapper():
                    try:
                        run()
                    finally:
                        server_ref._report_running = False

                threading.Thread(target=wrapper, daemon=True).start()
                return 200, {"status": "started",
                             "output_dir": str(output_dir)}

            def _serve_history(self):
                """Handle /api/history?provider=X&project=Y&limit=N queries."""
                from urllib.parse import urlparse, parse_qs
                parsed = urlparse(self.path)
                params = parse_qs(parsed.query)
                result = server_ref.event_store.query(
                    provider=params.get("provider", [None])[0],
                    project=params.get("project", [None])[0],
                    session_id=params.get("session_id", [None])[0],
                    event_type=params.get("event_type", [None])[0],
                    since=params.get("since", [None])[0],
                    limit=self._parse_int(params, "limit", 500),
                )
                self._serve_json(result)

            # --- GitHub API handlers ---
            def _serve_github_issues(self):
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                state = params.get("state", [None])[0]
                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.get_issues(
                        repo_id, state, issues_only=True))
                else:
                    self._serve_json([])

            def _serve_github_prs(self):
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.get_pr_pipeline(repo_id))
                else:
                    self._serve_json({})

            def _serve_github_milestones(self):
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.get_milestones(repo_id))
                else:
                    self._serve_json([])

            def _serve_github_project_board(self):
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.get_project_board(repo_id))
                else:
                    self._serve_json({})

            # --- Timeline API handlers ---
            def _serve_timeline_commits(self):
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                since = params.get("since", [None])[0]
                until = params.get("until", [None])[0]
                limit = self._parse_int(params, "limit", 50)
                if server_ref.git_store and repo_id:
                    self._serve_json(
                        server_ref.git_store.get_commits(repo_id, since=since, until=until, limit=limit)
                    )
                else:
                    self._serve_json([])

            def _serve_timeline_authors(self):
                from urllib.parse import urlparse, parse_qs
                from datetime import datetime, timedelta
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                # Si llegan since/until explícitos, usarlos; si no, fallback a days=7
                since = params.get("since", [None])[0]
                until = params.get("until", [None])[0]
                if not since:
                    days = self._parse_int(params, "days", 7)
                    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.get_author_stats(repo_id, since=since, until=until))
                else:
                    self._serve_json([])

            def _serve_timeline_hot_files(self):
                from urllib.parse import urlparse, parse_qs
                from datetime import datetime, timedelta
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                # Si llegan since/until explícitos, usarlos; si no, fallback a days=7
                since = params.get("since", [None])[0]
                until = params.get("until", [None])[0]
                limit = self._parse_int(params, "limit", 20)
                if not since:
                    days = self._parse_int(params, "days", 7)
                    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
                if server_ref.git_store and repo_id:
                    self._serve_json(
                        server_ref.git_store.get_hot_files(repo_id, since=since, until=until, limit=limit)
                    )
                else:
                    self._serve_json([])

            def _serve_timeline_digest(self):
                from urllib.parse import urlparse, parse_qs
                from datetime import datetime, timedelta
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                # Día local de [user] timezone (#81), no el del reloj del proceso.
                from hub import localtime
                _tz = localtime.user_timezone()
                _today = localtime.today(_tz)
                _yesterday = localtime.shift_day(_today, -1)
                date = params.get("date", [_yesterday])[0]
                period = params.get("period", ["daily"])[0]
                force = params.get("force", ["0"])[0] == "1"

                if not server_ref.git_store or not repo_id:
                    self._serve_json({"level": 0, "stats": {}, "text": ""})
                    return

                # Determinar si la fecha es de la semana actual
                today = datetime.strptime(_today, "%Y-%m-%d").date()
                current_week_start = today - timedelta(days=today.weekday())  # lunes de esta semana
                try:
                    req_date = datetime.strptime(date, "%Y-%m-%d").date()
                    is_historical = req_date < current_week_start
                except ValueError:
                    is_historical = False

                # force=True siempre habilita LLM; histórico sin force → no LLM
                allow_llm = force or not is_historical

                # Usar DigestEngine si disponible
                if server_ref.digest_engine:
                    # Obtener repo_name para display
                    repos = server_ref.git_store.list_repos()
                    repo_name = ""
                    for r in repos:
                        if r["id"] == repo_id:
                            repo_name = f"{r['owner']}/{r['repo_name']}"
                            break

                    if period == "weekly":
                        d = datetime.strptime(date, "%Y-%m-%d")
                        week_start = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
                        digest = server_ref.digest_engine.get_weekly_digest(
                            repo_id, week_start, repo_name,
                            force_refresh=force,
                            allow_llm=allow_llm
                        )
                    else:
                        digest = server_ref.digest_engine.get_daily_digest(
                            repo_id, date, repo_name,
                            force_refresh=force,
                            allow_llm=allow_llm
                        )

                    self._serve_json(digest)
                else:
                    # Fallback: L1 stats only
                    if period == "daily":
                        since, until = localtime.system_naive_range(date, date, _tz)
                    else:  # weekly
                        d = datetime.strptime(date, "%Y-%m-%d")
                        start = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
                        since, until = localtime.system_naive_range(
                            start, localtime.shift_day(start, 6), _tz)

                    commits = server_ref.git_store.count_commits(repo_id, since, until)
                    authors = server_ref.git_store.get_author_stats(repo_id, since, until)
                    hot_files = server_ref.git_store.get_hot_files(repo_id, since, until=until, limit=10)
                    loc_added = sum(a.get("insertions", 0) for a in authors)
                    loc_removed = sum(a.get("deletions", 0) for a in authors)

                    self._serve_json({
                        "level": 1,
                        "period": period,
                        "date": date,
                        "stats": {
                            "commits": commits,
                            "authors": authors,
                            "hot_files": hot_files,
                            "loc_added": loc_added,
                            "loc_removed": loc_removed,
                        },
                        "text": "",
                        "narrative": "",
                    })

            def _serve_timeline_pending(self):
                """Tus Pendientes — items asignados al github_handle."""
                from urllib.parse import urlparse, parse_qs
                from hub.config import load_config

                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")

                config = load_config()
                handle = config.github_handle

                if not handle or not server_ref.git_store or not repo_id:
                    self._serve_json({"handle": "", "items": []})
                    return

                all_issues = server_ref.git_store.get_issues(repo_id, state="open")
                pending = []
                for issue in all_issues:
                    assignees = issue.get("assignees", [])
                    if handle in assignees:
                        pending.append({
                            "number": issue["number"],
                            "title": issue["title"],
                            "is_pr": bool(issue.get("is_pull_request")),
                            "pr_state": issue.get("pr_state"),
                            "updated_at": issue.get("updated_at"),
                        })

                self._serve_json({"handle": handle, "items": pending})

            def _serve_timeline_digest_history(self):
                """Handle /api/timeline/digest-history?repo_id=&period=daily&limit=30"""
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                period = params.get("period", ["daily"])[0]
                limit = self._parse_int(params, "limit", 30)

                if server_ref.git_store and repo_id:
                    self._serve_json(server_ref.git_store.list_cached_digests(repo_id, period, limit))
                else:
                    self._serve_json([])

            def _serve_timeline_commit_days(self):
                """Días con commits + nivel de digest cacheado (si existe)."""
                from urllib.parse import urlparse, parse_qs
                params = parse_qs(urlparse(self.path).query)
                repo_id = self._parse_int(params, "repo_id")
                limit = self._parse_int(params, "limit", 30)

                if not server_ref.git_store or not repo_id:
                    self._serve_json([])
                    return

                # Días con commits
                commit_days = server_ref.git_store.get_commit_days(repo_id, limit=limit)
                # Digests cacheados existentes
                cached = {d["date"]: d["level"]
                          for d in server_ref.git_store.list_cached_digests(repo_id, "daily", limit)}

                result = [
                    {"date": day, "has_commits": True, "level": cached.get(day, 0)}
                    for day in commit_days
                ]
                self._serve_json(result)

            def log_message(self, format, *args):
                # Suppress default access log noise
                pass

            def handle(self):
                """Suppress noisy ConnectionResetError from browser disconnects."""
                try:
                    super().handle()
                except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                    pass

        return Handler
