"""Scheduling and rate limits for the tmux observer's LLM requests."""
from __future__ import annotations

import random
import threading
import time
from typing import Callable

from hub.log import get as get_logger
from hub.tmux.llm import LLMUnavailable
from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            Phrase)

_log = get_logger("TmuxScheduler")

MIN_INTERVAL = {
    LIGHT_RED: 20,
    LIGHT_AMBER: 60,
    LIGHT_GREEN: 60,
    LIGHT_GREY: 300,
}


class Scheduler:
    """Decide which panes are due and run their LLM jobs with limits."""

    def __init__(self, client, max_per_server: int = 2, jitter: float = 2.0,
                 clock=time.time, sleep=time.sleep):
        self.client = client
        self.max_per_server = max(1, int(max_per_server))
        self.jitter = max(0.0, float(jitter))
        self.clock = clock
        self.sleep = sleep

    def due(self, key: str, light: str, content_hash: str,
            last: Phrase | None) -> bool:
        """Whether a pane needs a new phrase now."""
        if last is None:
            return True
        if last.content_hash == content_hash:
            return False
        interval = MIN_INTERVAL.get(light, MIN_INTERVAL[LIGHT_GREY])
        return (self.clock() - last.generated_at) >= interval

    def plan(self, items: list[tuple[str, str, str, Phrase | None, bool]]) -> list[str]:
        """Due keys ordered by priority: new red, active, then the rest."""
        pending: list[tuple[int, float, str]] = []
        for key, light, content_hash, last, is_new_red in items:
            if not self.due(key, light, content_hash, last):
                continue
            if is_new_red:
                priority = 0
            elif light != LIGHT_GREY:
                priority = 1
            else:
                priority = 2
            age = last.generated_at if last is not None else 0.0
            pending.append((priority, age, key))
        pending.sort(key=lambda row: (row[0], row[1]))
        return [key for _priority, _age, key in pending]

    def run(self, jobs: list[tuple[str, Callable[[], Phrase]]]) -> dict[str, Phrase]:
        """Run the jobs in threads, bounded by ``max_per_server`` per server."""
        if not jobs:
            return {}
        servers = getattr(self.client, "servers", None)
        n_servers = len(servers) if servers else 1
        limit = max(1, self.max_per_server * n_servers)
        semaphore = threading.Semaphore(limit)
        results: dict[str, Phrase] = {}
        lock = threading.Lock()

        def worker(key: str, fn: Callable[[], Phrase]) -> None:
            phrase: Phrase | None = None
            try:
                with semaphore:
                    if self.jitter > 0:
                        self.sleep(random.uniform(0.0, self.jitter))
                    phrase = fn()
            except LLMUnavailable as exc:
                phrase = Phrase(text="", error=str(exc))
            except Exception as exc:
                _log.error("tmux scheduler job %s failed", key, exc_info=True)
                phrase = Phrase(text="", error=str(exc) or type(exc).__name__)
            if not isinstance(phrase, Phrase):
                phrase = Phrase(text="", error="respuesta inválida del LLM")
            with lock:
                results[key] = phrase

        threads = [
            threading.Thread(target=worker, args=(key, fn), daemon=True)
            for key, fn in jobs
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results
