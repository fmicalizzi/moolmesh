"""L3 LLM — Narrativa semántica en español a partir de los datos del digest."""
from __future__ import annotations
from typing import Any

from hub.digests.privacy import mask_repo_label, mask_repo_text


SYSTEM_PROMPT_DAILY = """Eres un analista senior de proyectos de software. Genera un resumen narrativo
detallado de la actividad de desarrollo del día. Responde siempre en español.

Regla de no especulación: usá únicamente los datos de este prompt.
Usá solo hechos que estén en los datos. No especules sobre causas, motivos ni
intenciones. No uses expresiones como "probablemente", "sugiere",
"posiblemente", "parece", "podría deberse" ni similares. No inventes PRs,
issues, archivos, autores, cifras, causas ni relaciones que no estén en esos
datos. Cada afirmación debe poder justificarse con los datos del prompt.
Si algo no está en los datos, no se menciona.

Estructura tu resumen en estas secciones (sin usar headers markdown, solo prosa con separación de párrafos):

1. **Panorama del día:** commits, líneas, autores y branches que figuran en los datos.
2. **Cambios:** enumerá los PRs e issues reales que aparecen, con número y título, y los datos asociados que figuren en el prompt.
3. **Estado y pendientes:** archivos con más cambios, issues cerrados, abiertos y stale que figuren en los datos; si hay contexto del día anterior, mencioná solo esos hechos.
4. **Cierre:** enumerá los pendientes que muestran los datos (issues abiertos/stale y PRs nuevos); no agregues prioridades, causas, motivos ni recomendaciones ausentes.

Sé específico con los números y títulos provistos. No uses frases genéricas. Máximo 500 palabras."""

SYSTEM_PROMPT_WEEKLY = """Eres un analista senior de proyectos de software. Genera un balance semanal narrativo detallado de la
actividad de desarrollo. Responde siempre en español.

Regla de no especulación: usá únicamente los datos de este prompt.
Usá solo hechos que estén en los datos. No especules sobre causas, motivos ni
intenciones. No uses expresiones como "probablemente", "sugiere",
"posiblemente", "parece", "podría deberse" ni similares. No inventes PRs,
issues, archivos, autores, cifras, causas ni relaciones que no estén en esos
datos. Cada afirmación debe poder justificarse con los datos del prompt.
Si algo no está en los datos, no se menciona.

Estructura tu resumen en estas secciones (sin usar headers markdown, solo prosa con separación de párrafos):

1. **Panorama general:** volumen total, principales contribuidores y branches. Si el prompt incluye contexto de la semana anterior, mencioná qué siguió y qué cambió usando solo esos datos; si no lo incluye, no compares con semanas anteriores ni supongas tendencias.
2. **Cambios:** enumerá los PRs e issues reales que aparecen, con número y título, y los datos asociados que figuren en el prompt.
3. **Archivos y branches:** archivos con más cambios y branches que figuran en los datos; describí solo esos hechos.
4. **Autores y paths:** autores y paths de archivos que figuran en los datos; no supongas áreas funcionales, silos ni dependencias ausentes.
5. **Estado y pendientes:** issues cerrados/abiertos, stale y archivos con más cambios que aparezcan en los datos; enumerá solo hechos.
6. **Cierre:** enumerá los pendientes que muestran los datos (issues abiertos/stale y PRs nuevos); no agregues prioridades, causas, motivos ni recomendaciones ausentes.

Sé específico con los números y títulos provistos. No uses frases genéricas. Máximo 800 palabras."""


def generate_daily_narrative(stats: dict[str, Any], repo_name: str,
                             date: str, ollama_client, context=None,
                             mask_repo: bool = False) -> str | None:
    """Genera narrativa L3 diaria usando el cliente LLM configurado."""
    if not ollama_client:
        return None

    user_content = _build_daily_prompt(
        stats, repo_name, date, context=context, mask_repo=mask_repo)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_DAILY},
        {"role": "user", "content": user_content},
    ]

    return ollama_client.chat(messages, max_tokens=1000)


def generate_weekly_narrative(stats: dict[str, Any], repo_name: str,
                              week_start: str, ollama_client, context=None,
                              mask_repo: bool = False) -> str | None:
    """Genera narrativa L3 semanal usando el cliente LLM configurado."""
    if not ollama_client:
        return None

    user_content = _build_weekly_prompt(
        stats, repo_name, week_start, context=context, mask_repo=mask_repo)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_WEEKLY},
        {"role": "user", "content": user_content},
    ]

    return ollama_client.chat(messages, max_tokens=1200)


def _mask(value: Any, repo_name: str, mask_repo: bool) -> str:
    text = "" if value is None else str(value)
    return mask_repo_text(text, repo_name) if mask_repo else text


def _build_daily_prompt(stats: dict, repo_name: str, date: str,
                        context: dict | None = None,
                        mask_repo: bool = False) -> str:
    """Construye el prompt con datos del día para el LLM."""
    repo_label = mask_repo_label(repo_name, mask_repo)
    parts = [f"Repo: {repo_label}, Fecha: {date}"]
    parts.append(f"Commits: {stats.get('commits', 0)}")
    parts.append(f"Líneas: +{stats.get('loc_added', 0)}/-{stats.get('loc_removed', 0)}")

    branches = stats.get("branches", [])
    if branches:
        branch_strs = [
            f"{_mask(b.get('name', ''), repo_name, mask_repo)} "
            f"({b.get('commits', 0)} commits)"
            for b in branches[:8]
        ]
        parts.append(f"Branches activas: {', '.join(branch_strs)}")

    authors = stats.get("authors", [])
    if authors:
        author_strs = [
            f"{_mask(a.get('author_name', ''), repo_name, mask_repo)} "
            f"({a.get('commits', 0)} commits)"
            for a in authors[:5]
        ]
        parts.append(f"Autores: {', '.join(author_strs)}")

    prs_merged = stats.get("prs_merged", [])
    if prs_merged:
        pr_strs = []
        for pr in prs_merged:
            title = _mask(pr.get("title", ""), repo_name, mask_repo)
            author = pr.get("author") or ""
            suffix = (f" — @{_mask(author, repo_name, mask_repo)}"
                      if author else "")
            pr_strs.append(
                f'#{pr.get("number", "?")} "{title}"{suffix}')
        parts.append(f"PRs mergeados: {', '.join(pr_strs)}")

    prs_opened = stats.get("prs_opened", [])
    if prs_opened:
        pr_strs = []
        for pr in prs_opened:
            title = _mask(pr.get("title", ""), repo_name, mask_repo)
            author = pr.get("author") or ""
            suffix = (f" — @{_mask(author, repo_name, mask_repo)}"
                      if author else "")
            pr_strs.append(
                f'#{pr.get("number", "?")} "{title}"{suffix}')
        parts.append(f"PRs nuevos: {', '.join(pr_strs)}")

    issues_closed = stats.get("issues_closed", [])
    if issues_closed:
        closed_strs = [
            f'#{i.get("number", "?")} '
            f'"{_mask(i.get("title", ""), repo_name, mask_repo)}"'
            for i in issues_closed
        ]
        parts.append(f"Issues cerrados: {', '.join(closed_strs)}")

    issues_opened = stats.get("issues_opened", [])
    if issues_opened:
        opened_strs = [
            f'#{i.get("number", "?")} '
            f'"{_mask(i.get("title", ""), repo_name, mask_repo)}"'
            for i in issues_opened
        ]
        parts.append(f"Issues nuevos: {', '.join(opened_strs)}")

    hot = stats.get("hot_files", [])
    if hot:
        file_strs = [
            f"{_mask(f.get('file_path', ''), repo_name, mask_repo)} "
            f"({f.get('changes', 0)}x)"
            for f in hot[:5]
        ]
        parts.append(f"Archivos calientes: {', '.join(file_strs)}")

    if context:
        if context.get("yesterday_summary"):
            parts.append("")
            parts.append(
                f"Contexto del día anterior ({context.get('yesterday_date')}):")
            parts.append(_mask(context["yesterday_summary"], repo_name,
                               mask_repo))

        if context.get("stale_issues"):
            parts.append("")
            stale_strs = []
            for i in context["stale_issues"][:5]:
                title = _mask(i.get("title", ""), repo_name, mask_repo)
                stale_strs.append(
                    f'#{i.get("number", "?")} "{title}" '
                    f'({i.get("days_open", "?")} días)')
            parts.append(f"Issues abiertos >3 días: {', '.join(stale_strs)}")

    return "\n".join(parts)


def _build_weekly_prompt(stats: dict, repo_name: str, week_start: str,
                         context: dict | None = None,
                         mask_repo: bool = False) -> str:
    """Construye el prompt con datos de la semana."""
    from datetime import datetime, timedelta
    end = datetime.strptime(week_start, "%Y-%m-%d") + timedelta(days=6)
    repo_label = mask_repo_label(repo_name, mask_repo)

    parts = [f"Repo: {repo_label}, Semana: {week_start} al {end.strftime('%Y-%m-%d')}"]
    parts.append(f"Commits totales: {stats.get('commits', 0)}")
    parts.append(f"Líneas: +{stats.get('loc_added', 0)}/-{stats.get('loc_removed', 0)}")

    authors = stats.get("authors", [])
    parts.append(f"Autores activos: {len(authors)}")
    for a in authors[:8]:
        parts.append(
            f"  – {_mask(a.get('author_name', ''), repo_name, mask_repo)}: "
            f"{a.get('commits', 0)}c "
            f"(+{a.get('insertions', 0)}/-{a.get('deletions', 0)})")

    branches = stats.get("branches", [])
    if branches:
        parts.append(f"Branches activas: {len(branches)}")
        for b in branches[:6]:
            parts.append(
                f"  – {_mask(b.get('name', ''), repo_name, mask_repo)}: "
                f"{b.get('commits', 0)} commits")

    prs_merged = stats.get("prs_merged", [])
    prs_opened = stats.get("prs_opened", [])
    parts.append(f"PRs mergeados: {len(prs_merged)}")
    parts.append(f"PRs nuevos: {len(prs_opened)}")
    if prs_merged:
        parts.append("PRs mergeados:")
        for pr in prs_merged:
            title = _mask(pr.get("title", ""), repo_name, mask_repo)
            author = pr.get("author") or ""
            suffix = (f" (@{_mask(author, repo_name, mask_repo)})"
                      if author else "")
            parts.append(
                f'  – #{pr.get("number", "?")}: "{title}"{suffix}')
    if prs_opened:
        parts.append("PRs nuevos:")
        for pr in prs_opened:
            title = _mask(pr.get("title", ""), repo_name, mask_repo)
            author = pr.get("author") or ""
            suffix = (f" (@{_mask(author, repo_name, mask_repo)})"
                      if author else "")
            parts.append(
                f'  – #{pr.get("number", "?")}: "{title}"{suffix}')

    issues_closed = stats.get("issues_closed", [])
    issues_opened = stats.get("issues_opened", [])
    parts.append(f"Issues cerrados: {len(issues_closed)}")
    parts.append(f"Issues nuevos: {len(issues_opened)}")
    if issues_closed:
        parts.append("Issues cerrados:")
        for issue in issues_closed:
            title = _mask(issue.get("title", ""), repo_name, mask_repo)
            parts.append(f'  – #{issue.get("number", "?")}: "{title}"')
    if issues_opened:
        parts.append("Issues nuevos:")
        for issue in issues_opened:
            title = _mask(issue.get("title", ""), repo_name, mask_repo)
            parts.append(f'  – #{issue.get("number", "?")}: "{title}"')

    hot = stats.get("hot_files", [])
    if hot:
        parts.append("Archivos más modificados:")
        for f in hot[:8]:
            parts.append(
                f"  – {_mask(f.get('file_path', ''), repo_name, mask_repo)}: "
                f"{f.get('changes', 0)} cambios "
                f"(+{f.get('insertions', 0)}/-{f.get('deletions', 0)})")

    if context and context.get("previous_week_summary"):
        parts.append("")
        parts.append(
            f"Contexto de la semana anterior "
            f"({context.get('previous_week_start')}, "
            f"fuente: {context.get('source', 'L2')}):")
        parts.append(_mask(context["previous_week_summary"], repo_name,
                           mask_repo))
        parts.append(
            "Mencioná qué siguió y qué cambió respecto de la semana anterior "
            "usando solo estos datos; no inventes.")

    return "\n".join(parts)
