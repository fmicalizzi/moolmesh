"""DigestEngine — Orquesta L1 Stats → L2 Template → L3 LLM con cache."""
from __future__ import annotations

from datetime import datetime

from hub.cache.git_store import GitStore
from hub.digests.stats import compute_daily_stats, compute_weekly_stats
from hub.digests.template import render_daily, render_weekly, render_technical_summary
from hub.digests.llm import generate_daily_narrative, generate_weekly_narrative
from hub.digests.privacy import mask_repo_text, should_mask_prompt
from hub.integrations.local_llm_client import LocalLLMError
from hub.localtime import local_day, shift_day, system_naive_range, user_timezone


class DigestEngine:
    """Motor de digests con cache en SQLite.

    Pipeline:
    1. Check cache en github.db (daily_digests table)
    2. Compute L1 stats (SQL puro, siempre funciona)
    3. Render L2 template (texto en español, siempre funciona)
    4. Try L3 via Ollama (fallback a L2 si falla)
    5. Cache resultado

    El digest siempre retorna al menos L2. L3 es un upgrade.
    """

    def __init__(self, git_store: GitStore, ollama_client=None, team=None,
                 hide_project_names: bool = False):
        self._store = git_store
        self._ollama = ollama_client
        # [team] (#83): None = read config.toml on each digest, so turning
        # the option on or off needs no restart.
        self._team = team
        self._hide_project_names = bool(hide_project_names)

    def _team_config(self):
        if self._team is not None:
            return self._team
        from hub.team import configured_team
        return configured_team()

    def get_daily_digest(self, repo_id: int, date: str,
                         repo_name: str = "",
                         force_refresh: bool = False,
                         allow_llm: bool = True) -> dict:
        """Obtiene digest diario. Usa cache si existe.

        Args:
            repo_id: ID en tabla repos
            date: "YYYY-MM-DD"
            repo_name: "owner/repo" para display
            force_refresh: ignorar cache y regenerar
            allow_llm: si False, nunca llama Ollama aunque esté disponible.
                      Usar False para fechas históricas (semanas anteriores)
                      salvo regeneración explícita. force_refresh=True
                      siempre implica allow_llm=True.

        Returns:
            {
                "level": 1|2|3,
                "period": "daily",
                "date": "YYYY-MM-DD",
                "stats": {...},     # L1 siempre presente
                "text": "...",      # L2 template o L3 narrativa
                "narrative": "...", # L3 narrativa o "" si no disponible
            }
        """
        # Check cache
        prev_l3 = None
        if not force_refresh:
            cached = self._load_cached(repo_id, date, "daily")
            if cached:
                return cached
        else:
            prev_l3 = self._store.get_digest(repo_id, date, "daily", 3)

        # L1: Stats
        stats = compute_daily_stats(self._store, repo_id, date,
                                    team=self._team_config())

        # L2: Template
        text = render_daily(stats, repo_name, date)
        level = 2

        # Computar contexto de continuidad
        context = self._build_continuity_context(repo_id, date, repo_name)

        # L3: LLM narrative (optional upgrade)
        # Solo llamar Ollama si está permitido Y disponible
        narrative = ""
        ollama_status = "not_configured"
        if self._ollama and (allow_llm or force_refresh):
            ollama_status = "attempted"
            mask_repo = should_mask_prompt(
                self._hide_project_names, self._ollama)
            try:
                result = generate_daily_narrative(
                    stats, repo_name, date, self._ollama, context=context,
                    mask_repo=mask_repo)
            except LocalLLMError:
                result = None
            if result:
                narrative = result
                level = 3
                ollama_status = "success"
            else:
                ollama_status = "failed"
        elif not (allow_llm or force_refresh):
            ollama_status = "skipped_historical"

        # Resumen técnico programático (siempre presente)
        technical = render_technical_summary(stats, repo_name, date)

        digest = {
            "level": level,
            "period": "daily",
            "date": date,
            "stats": stats,
            "text": narrative if narrative else text,
            "narrative": narrative,
            "technical_summary": technical,
            "ollama_status": ollama_status,
        }

        return self._store_generated(
            repo_id, date, "daily", level, digest, force_refresh, prev_l3)

    def get_weekly_digest(self, repo_id: int, week_start: str,
                          repo_name: str = "",
                          force_refresh: bool = False,
                          allow_llm: bool = True) -> dict:
        """Obtiene digest semanal. week_start debe ser un lunes ("YYYY-MM-DD").

        Args:
            repo_id: ID en tabla repos
            week_start: "YYYY-MM-DD" (lunes de la semana)
            repo_name: "owner/repo" para display
            force_refresh: ignorar cache y regenerar
            allow_llm: si False, nunca llama Ollama aunque esté disponible.
                      Usar False para semanas históricas salvo regeneración
                      explícita. force_refresh=True siempre implica allow_llm=True.
        """
        prev_l3 = None
        if not force_refresh:
            cached = self._load_cached(repo_id, week_start, "weekly")
            if cached:
                return cached
        else:
            prev_l3 = self._store.get_digest(repo_id, week_start, "weekly", 3)

        stats = compute_weekly_stats(self._store, repo_id, week_start,
                                     team=self._team_config())
        text = render_weekly(stats, repo_name, week_start)
        level = 2

        # L3: LLM narrative (optional upgrade)
        # Solo llamar Ollama si está permitido Y disponible
        narrative = ""
        ollama_status = "not_configured"
        weekly_context = {}
        if self._ollama and (allow_llm or force_refresh):
            ollama_status = "attempted"
            mask_repo = should_mask_prompt(
                self._hide_project_names, self._ollama)
            weekly_context = self._build_weekly_context(
                repo_id, week_start, repo_name, mask_repo)
            try:
                result = generate_weekly_narrative(
                    stats, repo_name, week_start, self._ollama,
                    context=weekly_context, mask_repo=mask_repo)
            except LocalLLMError:
                result = None
            if result:
                narrative = result
                level = 3
                ollama_status = "success"
            else:
                ollama_status = "failed"
        elif not (allow_llm or force_refresh):
            ollama_status = "skipped_historical"

        # Resumen técnico programático (siempre presente)
        technical = render_technical_summary(stats, repo_name, week_start)

        digest = {
            "level": level,
            "period": "weekly",
            "date": week_start,
            "stats": stats,
            "text": narrative if narrative else text,
            "narrative": narrative,
            "technical_summary": technical,
            "ollama_status": ollama_status,
        }

        return self._store_generated(
            repo_id, week_start, "weekly", level, digest, force_refresh,
            prev_l3)

    def _build_weekly_context(self, repo_id: int, week_start: str,
                              repo_name: str, mask_repo: bool) -> dict:
        prev_week = shift_day(week_start, -7)
        cached = self._store.get_digest(repo_id, prev_week, "weekly", 3)
        if cached:
            text = (cached.get("narrative") or cached.get("text") or "").strip()
            if text:
                summary = text[:1200] + ("…" if len(text) > 1200 else "")
                if mask_repo:
                    summary = mask_repo_text(summary, repo_name)
                return {
                    "previous_week_start": prev_week,
                    "source": "L3",
                    "previous_week_summary": summary,
                }
        stats = compute_weekly_stats(self._store, repo_id, prev_week,
                                     team=self._team_config())
        summary = _weekly_figures_summary(stats)
        if mask_repo:
            summary = mask_repo_text(summary, repo_name)
        return {
            "previous_week_start": prev_week,
            "source": "L2",
            "previous_week_summary": summary,
        }

    def _build_continuity_context(self, repo_id: int, date: str, repo_name: str) -> dict:
        """Construye contexto del día anterior + issues stale para continuidad."""
        context = {}

        # 1. Resumen del día anterior — día LOCAL (#81), misma definición
        #    que compute_daily_stats.
        tz = user_timezone()
        prev_date = shift_day(date, -1)
        prev_since, prev_until = system_naive_range(prev_date, prev_date, tz)

        prev_commits = self._store.count_commits(repo_id, prev_since, prev_until)

        # Issues abiertos/cerrados ayer
        all_issues = self._store.get_issues(repo_id)

        def _on_prev(ts) -> bool:
            return bool(ts) and local_day(ts, tz) == prev_date

        prev_issues_opened = [i["number"] for i in all_issues
                              if _on_prev(i.get("created_at"))
                              and not i.get("is_pull_request")]
        prev_issues_closed = [i["number"] for i in all_issues
                              if _on_prev(i.get("closed_at"))
                              and not i.get("is_pull_request")]
        prev_prs_merged = [i["number"] for i in all_issues
                           if _on_prev(i.get("pr_merged_at"))
                           and i.get("is_pull_request")]

        if prev_commits or prev_issues_opened or prev_issues_closed or prev_prs_merged:
            summary_parts = []
            if prev_commits:
                summary_parts.append(f"{prev_commits} commits")
            if prev_prs_merged:
                summary_parts.append(f"PRs mergeados: {', '.join(f'#{n}' for n in prev_prs_merged)}")
            if prev_issues_opened:
                summary_parts.append(f"issues abiertos: {', '.join(f'#{n}' for n in prev_issues_opened)}")
            if prev_issues_closed:
                summary_parts.append(f"issues cerrados: {', '.join(f'#{n}' for n in prev_issues_closed)}")

            context["yesterday_date"] = prev_date
            context["yesterday_summary"] = "; ".join(summary_parts)

        # 2. Issues stale (>3 días abiertos)
        stale = []
        for issue in all_issues:
            if issue["state"] == "open" and not issue.get("is_pull_request"):
                created = local_day(issue.get("created_at"), tz)
                if created:
                    try:
                        days_open = (datetime.strptime(date, "%Y-%m-%d") -
                                    datetime.strptime(created, "%Y-%m-%d")).days
                        if days_open > 3:
                            stale.append({
                                "number": issue["number"],
                                "title": issue["title"],
                                "days_open": days_open,
                            })
                    except ValueError:
                        pass

        if stale:
            context["stale_issues"] = sorted(stale, key=lambda x: -x["days_open"])[:5]

        return context

    def _load_cached(self, repo_id: int, date: str, period: str) -> dict | None:
        """Intenta cargar del cache. Prioriza L3 > L2."""
        for level in (3, 2):
            cached = self._store.get_digest(repo_id, date, period, level)
            if cached:
                return cached
        return None

    def _store_generated(self, repo_id: int, date: str, period: str,
                         level: int, digest: dict, force_refresh: bool,
                         prev_l3: dict | None) -> dict:
        """Guarda el resultado sin perder un L3 previo si el LLM falló."""
        if force_refresh and level != 3 and prev_l3 is not None:
            return prev_l3
        if force_refresh:
            self._store.delete_cached(repo_id, date, period)
        self._save_cached(repo_id, date, period, level, digest)
        return digest

    def _save_cached(self, repo_id: int, date: str, period: str,
                     level: int, digest: dict) -> None:
        """Guarda en cache."""
        self._store.store_digest(repo_id, date, period, level, digest)

def _weekly_figures_summary(stats: dict) -> str:
    parts = [
        f"Commits: {stats.get('commits', 0)}",
        f"Líneas: +{stats.get('loc_added', 0)}/-{stats.get('loc_removed', 0)}",
        f"Autores activos: {len(stats.get('authors', []))}",
        f"PRs mergeados: {len(stats.get('prs_merged', []))}",
        f"PRs nuevos: {len(stats.get('prs_opened', []))}",
        f"Issues cerrados: {len(stats.get('issues_closed', []))}",
        f"Issues nuevos: {len(stats.get('issues_opened', []))}",
    ]
    authors = stats.get("authors", [])
    if authors:
        top = ", ".join(
            f"{a.get('author_name', '')} ({a.get('commits', 0)})"
            for a in authors[:3])
        parts.append(f"Top autores: {top}")
    merged = stats.get("prs_merged", [])
    if merged:
        parts.append("PRs mergeados destacados: " + ", ".join(
            f'#{pr.get("number", "?")} "{pr.get("title", "")}"'
            for pr in merged[:5]))
    closed = stats.get("issues_closed", [])
    if closed:
        parts.append("Issues cerrados destacados: " + ", ".join(
            f'#{i.get("number", "?")} "{i.get("title", "")}"'
            for i in closed[:5]))
    hot = stats.get("hot_files", [])
    if hot:
        parts.append("Archivos calientes: " + ", ".join(
            f"{f.get('file_path', '')} ({f.get('changes', 0)}x)"
            for f in hot[:3]))
    return "; ".join(parts)
