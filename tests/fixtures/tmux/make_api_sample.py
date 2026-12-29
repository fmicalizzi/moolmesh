"""Regenerates api_sample.json, the synthetic /api/tmux document the view is built against.

Run from the repo root: python tests/fixtures/tmux/make_api_sample.py
Neutral data only (acme / globex / widget-services), no real pane content.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from hub.tmux.model import (AgentLink, HostStatus, PaneRaw, PaneView, Phrase,  # noqa: E402
                            Signals, api_document)

NOW = 1_800_000_000.0


def pane(host, session, widx, wname, wid, pid, pidx, cmd, path,
         top=0, left=0):
    return PaneRaw(host=host, session=session, window_index=widx, window_name=wname,
                   window_id=wid, pane_id=pid, pane_index=pidx, pid=1000 + pidx,
                   command=cmd, path=path, title="", active=pidx == 0, dead=False,
                   window_activity=int(NOW) - 30, width=120, height=40,
                   pane_top=top, pane_left=left)


views = [
    PaneView(pane("devbox", "lab", 1, "acme", "@1", "%1", 0, "claude", "/Users/u/work/acme"),
             Signals("ESPERA", "rojo", ["pide permiso"], "h1", NOW - 25, "acme",
                     agent=AgentLink("claude", "sess-acme-1", "acme tests", "busy")),
             Phrase("Claude espera permiso para ejecutar git push en acme", "rojo",
                    "pide permiso", NOW - 20, "srv-a", "h1")),
    PaneView(pane("devbox", "lab", 1, "acme", "@1", "%2", 1, "bash", "/Users/u/work/acme"),
             Signals("QUIETO", "gris", [], "h2", NOW - 3600, "acme"),
             Phrase("Shell inactiva en el repo acme", "gris", "", NOW - 900, "srv-a", "h2")),
    PaneView(pane("devbox", "lab", 2, "globex", "@2", "%3", 0, "opencode", "/Users/u/work/globex",
                  top=20, left=0),
             Signals("ACTIVO", "verde", ["trabajando"], "h3", NOW - 5, "globex"),
             Phrase("OpenCode corre la suite de tests de globex", "verde", "", NOW - 40, "srv-b", "h3")),
    PaneView(pane("devbox", "lab", 2, "globex", "@2", "%4", 1, "bash", "/Users/u/work/globex",
                  top=0, left=0),
             Signals("ERROR", "rojo", ["error al final"], "h4", NOW - 60, "globex"),
             Phrase("El build de globex terminó con un error de importación", "rojo",
                    "error", NOW - 50, "srv-a", "h4", error="timeout del servidor; se conserva la frase anterior")),
    PaneView(pane("devbox", "lab", 3, "logs", "@3", "%5", 0, "tail", "/Users/u/work/widget-services"),
             Signals("QUIETO", "ambar", ["sin salida hace 12 min"], "h5", NOW - 720, "widget-services"),
             None),
    PaneView(pane("devbox", "lab", 3, "logs", "@3", "%6", 1, "bash", "/Users/u/work/initech",
                  top=0, left=40),
             Signals("QUIETO", "gris", ["oculto por privacidad"], "h6", NOW - 300, "", private=True),
             Phrase("oculto por privacidad", None, "", NOW - 300, "", "h6")),
]
for view, cat in zip(views, ["agente", "shell_inactiva", "agente", "shell_ejecutando",
                             "servidor", "shell_inactiva"]):
    view.signals.category = cat
views[2].signals.agent = AgentLink("opencode", "ses-globex-7", "globex tests", "",
                                   confidence="probable", last_event_at=NOW - 12)
views[0].signals.agent.last_event_at = NOW - 30
views[0].signals.provider = "claude"
views[0].raw.role_label = "ORQUESTADOR"
views[2].signals.provider = "opencode"
for view, loc in zip(views, ["proyecto acme", "proyecto acme", "proyecto globex",
                              "proyecto globex", "proyecto widget-services", ""]):
    view.signals.location = loc
views[0].phrase.detail = "git push origin main pendiente de aprobación; 3 commits locales sin subir"
views[2].phrase.detail = "pytest: 412 pasaron, 0 fallaron, 3 omitidos hasta ahora; corriendo tests/test_api.py"
views[3].phrase.detail = "ImportError: cannot import name 'Client' from 'globex.api'"
for view, att in zip(views, [
        SimpleNamespace(activity="quieto", attention="te_necesita", light="rojo",
                        reason="pide permiso", finished_at=None,
                        last_activity_at=None, seen=False,
                        light_changed_at=NOW - 25),
        SimpleNamespace(activity="quieto", attention="nada", light="gris",
                        reason="inactiva", finished_at=None,
                        last_activity_at=None, seen=False,
                        light_changed_at=NOW - 3600),
        SimpleNamespace(activity="trabajando", attention="nada", light="verde",
                        reason="trabajando", finished_at=None,
                        last_activity_at=NOW - 5, seen=False,
                        light_changed_at=NOW - 5),
        SimpleNamespace(activity="quieto", attention="te_necesita", light="rojo",
                        reason="error al final", finished_at=None,
                        last_activity_at=None, seen=False,
                        light_changed_at=NOW - 60),
        SimpleNamespace(activity="quieto", attention="para_revisar", light="ambar",
                        reason="terminó, para revisar", finished_at=NOW - 720,
                        last_activity_at=None, seen=False,
                        light_changed_at=NOW - 720),
        SimpleNamespace(activity="quieto", attention="nada", light="gris",
                        reason="oculto por privacidad", finished_at=None,
                        last_activity_at=None, seen=False,
                        light_changed_at=NOW - 300)]):
    view.attention = att
hosts = [HostStatus("devbox", True, "ok", "", NOW - 2),
         HostStatus("buildhost", False, "sin conexión", "ssh: tiempo de conexión agotado", NOW - 14),
         HostStatus("lab-mini", False, "sin sesiones", "", NOW - 9)]
summaries = {
    "devbox/lab/@1": Phrase(
        "acme: Claude espera permiso; la shell está libre", None, "", NOW - 20,
        "srv-a", bullets=[
            "ORQUESTADOR: Claude espera permiso para ejecutar git push en acme",
            "Shell inactiva en el repo acme",
        ],
        full_text=("Claude espera permiso para ejecutar git push en acme; "
                   "la shell está inactiva en el mismo proyecto."),
        pane_ids=["devbox/%1", "devbox/%2"], revision=2),
    "devbox/lab/@2": Phrase(
        "globex: tests en curso y un build roto", None, "", NOW - 45, "srv-b",
        bullets=[
            "OpenCode corre la suite de tests de globex",
            "El build de globex falló con un error de importación",
        ],
        full_text=("OpenCode está corriendo la suite de tests de globex y "
                   "hay un build roto por un error de importación."),
        pane_ids=["devbox/%3", "devbox/%4"], revision=1),
}
llm = {"servers": [{"name": "srv-a", "ok": True, "inflight": 1, "last_error": ""},
                   {"name": "srv-b", "ok": True, "inflight": 0, "last_error": ""}],
       "queue": 2, "requests_per_min": 6.0}
doc = api_document(hosts, views, summaries, llm, NOW,
                   muted={"devbox:lab:logs"})
out = Path(__file__).with_name("api_sample.json")
out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(out)
