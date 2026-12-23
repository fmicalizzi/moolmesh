"""hub.tmux.scheduler: intervals, priority plan, bounded concurrency, jitter."""
import threading
import time

from hub.tmux.llm import LLMUnavailable
from hub.tmux.model import LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED, Phrase
from hub.tmux.scheduler import MIN_INTERVAL, Scheduler


class _Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class _FakeClient:
    def __init__(self, n_servers=2):
        self.servers = [object() for _ in range(n_servers)]


def _phrase(when, content_hash="h", text="ok"):
    return Phrase(text=text, light=LIGHT_GREEN, generated_at=when,
                  content_hash=content_hash)


def test_min_interval_values():
    assert MIN_INTERVAL == {"rojo": 20, "ambar": 60, "verde": 60, "gris": 300}


def test_due_follows_hash_and_interval():
    clock = _Clock(1000)
    sched = Scheduler(_FakeClient(), clock=clock, sleep=lambda _d: None)
    assert sched.due("k", LIGHT_RED, "h1", None) is True
    last = _phrase(990, "h1")
    assert sched.due("k", LIGHT_RED, "h1", last) is False
    assert sched.due("k", LIGHT_RED, "h2", last) is False  # 10s < 20
    assert sched.due("k", LIGHT_GREEN, "h2", last) is False   # 10 < 60
    assert sched.due("k", LIGHT_AMBER, "h2", _phrase(940, "h1")) is True
    assert sched.due("k", LIGHT_GREY, "h2", _phrase(700, "h1")) is True  # 300
    assert sched.due("k", LIGHT_GREY, "h2", _phrase(701, "h1")) is False  # 299


def test_plan_priorities_and_tiebreak():
    clock = _Clock(2000)
    sched = Scheduler(_FakeClient(), clock=clock, sleep=lambda _d: None)
    old = lambda h, t: _phrase(t, h)
    items = [
        ("grey-old", LIGHT_GREY, "h2", old("h1", 1000), False),
        ("active-old", LIGHT_GREEN, "h2", old("h1", 1000), False),
        ("active-new", LIGHT_AMBER, "h2", old("h1", 1500), False),
        ("red-new", LIGHT_RED, "h2", old("h1", 1900), True),
        ("unchanged", LIGHT_RED, "h1", old("h1", 1), False),
        ("active-no-last", LIGHT_GREEN, "h3", None, False),
    ]
    plan = sched.plan(items)
    assert plan == ["red-new", "active-no-last", "active-old", "active-new", "grey-old"]


def test_run_bounds_concurrency_per_server():
    current = 0
    peak = 0
    lock = threading.Lock()

    def job():
        nonlocal current, peak
        with lock:
            current += 1
            peak = max(peak, current)
        time.sleep(0.03)
        with lock:
            current -= 1
        return Phrase(text="ok")

    sched = Scheduler(_FakeClient(n_servers=2), max_per_server=2, jitter=0)
    jobs = [(f"k{i}", job) for i in range(12)]
    out = sched.run(jobs)
    assert set(out) == {f"k{i}" for i in range(12)}
    assert peak <= 4


def test_run_one_server_limits_to_two():
    current = 0
    peak = 0
    lock = threading.Lock()

    def job():
        nonlocal current, peak
        with lock:
            current += 1
            peak = max(peak, current)
        time.sleep(0.03)
        with lock:
            current -= 1
        return Phrase(text="ok")

    sched = Scheduler(_FakeClient(n_servers=1), max_per_server=2, jitter=0)
    sched.run([(f"k{i}", job) for i in range(8)])
    assert peak <= 2


def test_run_catches_llm_unavailable_and_other_errors():
    def raises_unavailable():
        raise LLMUnavailable("s1: HTTP 503")

    def raises_other():
        raise RuntimeError("boom")

    def works():
        return Phrase(text="bien")

    sched = Scheduler(_FakeClient(), jitter=0)
    out = sched.run([("a", raises_unavailable), ("b", raises_other), ("c", works)])
    assert out["a"].text == "" and out["a"].error == "s1: HTTP 503"
    assert out["b"].text == "" and out["b"].error
    assert out["c"].text == "bien" and out["c"].error == ""


def test_run_applies_jitter_with_injected_sleep():
    delays = []
    sched = Scheduler(_FakeClient(), jitter=0.5,
                      sleep=lambda d: delays.append(d))
    sched.run([(f"k{i}", lambda: Phrase(text="ok")) for i in range(4)])
    assert len(delays) == 4
    assert all(0.0 <= d <= 0.5 for d in delays)
