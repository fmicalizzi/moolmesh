"""Backfill missing L3 digests for past days or complete weeks."""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Callable

from hub import localtime
from hub.cache.git_store import GitStore
from hub.config import masked_label
from hub.digests.engine import DigestEngine
from hub.digests.stats import compute_daily_stats, compute_weekly_stats
from hub.integrations.local_llm_client import LocalLLMError

DEFAULT_MAX_CONCURRENT = 1
ESTIMATED_SECONDS_PER_DIGEST = 30.0


class BackfillError(ValueError):
    """Invalid arguments or prerequisites for ``mool digest backfill``."""


def resolve_since(since: str, today_day: str | None = None) -> tuple[str, str]:
    """Resolve ``--since`` to an inclusive ``(start, end)`` range ending yesterday."""
    if not isinstance(since, str) or not since.strip():
        raise BackfillError("--since es obligatorio (60d, Nw o YYYY-MM-DD)")
    if today_day is None:
        today_day = localtime.today()
    end = localtime.shift_day(today_day, -1)
    raw = since.strip()
    match = re.fullmatch(r"(\d+)([dw])", raw.lower())
    if match:
        amount = int(match.group(1))
        if amount <= 0:
            raise BackfillError(
                f"--since inválido: {since!r} (N debe ser mayor que 0)")
        days = amount if match.group(2) == "d" else 7 * amount
        start = localtime.shift_day(today_day, -days)
    else:
        try:
            date.fromisoformat(raw)
        except ValueError as exc:
            raise BackfillError(
                f"--since inválido: {since!r} (usá 60d, Nw o YYYY-MM-DD)"
            ) from exc
        start = raw
    if start > end:
        raise BackfillError(
            f"--since inválido: {since!r} no deja días hasta ayer")
    return start, end


def daily_dates(start: str, end: str) -> list[str]:
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    out: list[str] = []
    current = first
    while current <= last:
        out.append(current.isoformat())
        current += timedelta(days=1)
    return out


def weekly_starts(start: str, end: str) -> list[str]:
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    current = first + timedelta(days=(7 - first.weekday()) % 7)
    out: list[str] = []
    while current + timedelta(days=6) <= last:
        out.append(current.isoformat())
        current += timedelta(days=7)
    return out


def enumerate_dates(period: str, start: str, end: str) -> list[str]:
    if period == "daily":
        return daily_dates(start, end)
    if period == "weekly":
        return weekly_starts(start, end)
    raise BackfillError(f"--period inválido: {period!r} (daily o weekly)")


def _repo_label(repo: dict) -> str:
    owner = repo.get("owner") or ""
    name = repo.get("repo_name") or ""
    if owner and name:
        return f"{owner}/{name}"
    return name or repo.get("path") or f"repo-{repo.get('id', '?')}"


def select_repos(repos: list[dict], spec: str | None) -> list[dict]:
    if not spec:
        return list(repos)
    target = str(spec).strip()
    matches = [
        repo for repo in repos
        if target in {
            _repo_label(repo),
            repo.get("repo_name") or "",
            repo.get("path") or "",
            str(repo.get("id", "")),
        }
    ]
    if not matches:
        raise BackfillError(
            "--repo no coincide con ningún repositorio registrado")
    if len(matches) > 1:
        exact = [repo for repo in matches if _repo_label(repo) == target]
        if len(exact) == 1:
            return exact
        raise BackfillError("--repo es ambiguo: coincide con varios repositorios")
    return matches


def _has_activity(stats: dict) -> bool:
    return bool(
        stats.get("commits")
        or stats.get("prs_merged")
        or stats.get("prs_opened")
        or stats.get("issues_closed")
        or stats.get("issues_opened")
    )


def _classify(store: GitStore, repo_id: int, value: str, period: str) -> str:
    if store.get_digest(repo_id, value, period, 3) is not None:
        return "skip_l3"
    if period == "daily":
        stats = compute_daily_stats(store, repo_id, value)
    else:
        stats = compute_weekly_stats(store, repo_id, value)
    if not _has_activity(stats):
        return "skip_empty"
    return "pending"


def _client_diag(client, name: str) -> str:
    value = getattr(client, name, "")
    return value if isinstance(value, str) else ""


def _run_task(engine: DigestEngine, client, repo: dict, value: str,
              period: str, clock: Callable[[], float]) -> dict[str, Any]:
    repo_name = _repo_label(repo)
    started = clock()
    try:
        if period == "daily":
            digest = engine.get_daily_digest(
                repo["id"], value, repo_name, force_refresh=True)
        else:
            digest = engine.get_weekly_digest(
                repo["id"], value, repo_name, force_refresh=True)
    except LocalLLMError as exc:
        elapsed = max(0.0, float(clock() - started))
        return {"ok": False, "elapsed": elapsed, "reason": str(exc)}
    except Exception as exc:
        elapsed = max(0.0, float(clock() - started))
        return {"ok": False, "elapsed": elapsed,
                "reason": type(exc).__name__}
    elapsed = max(0.0, float(clock() - started))
    if digest and digest.get("level") == 3 and digest.get("ollama_status") == "success":
        server = (_client_diag(client, "last_call_server")
                  or _client_diag(client, "last_server") or "?")
        return {"ok": True, "elapsed": elapsed, "server": server}
    reason = (_client_diag(client, "last_call_error")
              or _client_diag(client, "last_error")
              or (digest or {}).get("ollama_status") or "LLM sin respuesta")
    if reason in ("failed", "attempted", "not_configured"):
        reason = "LLM sin respuesta"
    return {"ok": False, "elapsed": elapsed, "reason": reason}


def run_backfill(store: GitStore, client, *, since: str,
                 period: str = "daily", repo_filter: str | None = None,
                 dry_run: bool = False, hide_project_names: bool = False,
                 today_day: str | None = None,
                 max_concurrent: int = DEFAULT_MAX_CONCURRENT,
                 emit: Callable[[str], None] | None = None,
                 clock: Callable[[], float] | None = None) -> dict[str, Any]:
    """Generate missing L3 digests, skipping existing L3 and empty periods."""
    if isinstance(max_concurrent, bool):
        raise BackfillError("--max-concurrent debe ser un entero >= 1")
    try:
        cap = int(max_concurrent)
    except (TypeError, ValueError) as exc:
        raise BackfillError(
            "--max-concurrent debe ser un entero >= 1") from exc
    if cap < 1:
        raise BackfillError("--max-concurrent debe ser un entero >= 1")
    if period not in ("daily", "weekly"):
        raise BackfillError(f"--period inválido: {period!r} (daily o weekly)")
    emit_out = emit or (lambda line: print(line, flush=True))
    clock = clock or time.monotonic
    start_day, end_day = resolve_since(since, today_day)
    dates = enumerate_dates(period, start_day, end_day)
    all_repos = store.list_repos()
    repos = select_repos(all_repos, repo_filter)

    planned: list[dict[str, Any]] = []
    for repo in repos:
        real_label = _repo_label(repo)
        display = masked_label(real_label, True) if hide_project_names else real_label
        for value in dates:
            planned.append({
                "repo_id": repo["id"],
                "repo": repo,
                "display": display,
                "date": value,
                "period": period,
                "status": _classify(store, repo["id"], value, period),
            })
    total = len(planned)

    def _skip_line(index: int, entry: dict) -> str:
        reason = ("L3 existente" if entry["status"] == "skip_l3"
                  else "sin actividad")
        return (f"[{index}/{total}] {entry['display']} {entry['date']} "
                f"{entry['period']} → skip ({reason})")

    if dry_run:
        pending = skipped_l3 = skipped_empty = 0
        for index, entry in enumerate(planned, 1):
            if entry["status"] == "pending":
                pending += 1
                emit_out(
                    f"[{index}/{total}] {entry['display']} {entry['date']} "
                    f"{entry['period']} → pendiente "
                    f"(estimado {ESTIMATED_SECONDS_PER_DIGEST:.0f}s)")
            elif entry["status"] == "skip_l3":
                skipped_l3 += 1
                emit_out(_skip_line(index, entry))
            else:
                skipped_empty += 1
                emit_out(_skip_line(index, entry))
        estimate = pending * ESTIMATED_SECONDS_PER_DIGEST
        skipped = skipped_l3 + skipped_empty
        emit_out(
            f"Resumen (dry-run): a generar={pending}, salteados={skipped} "
            f"(L3={skipped_l3}, vacíos={skipped_empty}), total={total}; "
            f"tiempo estimado={estimate:.0f}s ({estimate / 60:.1f} min, "
            f"~{ESTIMATED_SECONDS_PER_DIGEST:.0f}s por digest); "
            "sin llamadas al LLM.")
        return {
            "dry_run": True, "total": total, "ok": 0, "failed": 0,
            "skipped": skipped, "skipped_l3": skipped_l3,
            "skipped_empty": skipped_empty, "pending": pending,
            "estimated_seconds": estimate, "elapsed": 0.0,
            "avg_seconds": 0.0, "tasks": planned,
        }

    if client is None:
        raise BackfillError("mool digest backfill requiere un cliente LLM")
    if hasattr(client, "with_max_concurrent"):
        client = client.with_max_concurrent(cap)
    engine = DigestEngine(store, client,
                          hide_project_names=hide_project_names)
    run_started = clock()
    ok = failed = skipped_l3 = skipped_empty = 0
    ok_durations: list[float] = []

    pending_entries: list[tuple[int, dict[str, Any]]] = []
    for index, entry in enumerate(planned, 1):
        if entry["status"] == "skip_l3":
            skipped_l3 += 1
            emit_out(_skip_line(index, entry))
        elif entry["status"] == "skip_empty":
            skipped_empty += 1
            emit_out(_skip_line(index, entry))
        else:
            pending_entries.append((index, entry))

    if pending_entries:
        servers = getattr(client, "servers", None)
        server_count = len(servers) if isinstance(servers, list) and servers else 1
        workers = max(1, cap * max(1, server_count))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(_run_task, engine, client, entry["repo"],
                            entry["date"], entry["period"], clock):
                    (index, entry)
                for index, entry in pending_entries
            }
            for future in as_completed(future_map):
                index, entry = future_map[future]
                try:
                    result = future.result()
                except Exception as exc:
                    result = {"ok": False, "elapsed": 0.0,
                              "reason": type(exc).__name__}
                if result["ok"]:
                    ok += 1
                    ok_durations.append(result["elapsed"])
                    emit_out(
                        f"[{index}/{total}] {entry['display']} "
                        f"{entry['date']} {entry['period']} → L3 ok "
                        f"({result['server']}, {result['elapsed']:.1f}s)")
                else:
                    failed += 1
                    entry["error"] = result.get("reason", "")
                    emit_out(
                        f"[{index}/{total}] {entry['display']} "
                        f"{entry['date']} {entry['period']} → fallo "
                        f"({result.get('reason', 'error')})")
                entry["result"] = "ok" if result["ok"] else "failed"

    elapsed = max(0.0, float(clock() - run_started))
    avg = (sum(ok_durations) / len(ok_durations)) if ok_durations else 0.0
    skipped = skipped_l3 + skipped_empty
    emit_out(
        f"Resumen: ok={ok}, fallos={failed}, salteados={skipped} "
        f"(L3={skipped_l3}, vacíos={skipped_empty}), "
        f"promedio={avg:.1f}s por digest, total={elapsed:.1f}s")
    return {
        "dry_run": False, "total": total, "ok": ok, "failed": failed,
        "skipped": skipped, "skipped_l3": skipped_l3,
        "skipped_empty": skipped_empty, "elapsed": elapsed,
        "avg_seconds": avg, "tasks": planned,
    }
