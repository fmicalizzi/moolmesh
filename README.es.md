> [English version](https://github.com/fmicalizzi/moolmesh/blob/main/README.md)

<p align="center">
  <img src="https://raw.githubusercontent.com/fmicalizzi/moolmesh/main/docs/cli-banner.svg" alt="MoolMesh CLI" width="560">
</p>

# MoolMesh

**La malla de contexto para agentes autónomos.**

Observabilidad unificada, telemetría y coordinación entre agentes — ejecutándose completamente en tu máquina.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/fmicalizzi/moolmesh/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://python.org)
[![Tests: 3500 passing](https://img.shields.io/badge/Tests-3500%20passing-green.svg)](#desarrollo)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-brightgreen.svg)](#)
[![PyPI](https://img.shields.io/pypi/v/moolmesh.svg)](https://pypi.org/project/moolmesh/)

---

## ¿Por qué MoolMesh?

El desarrollo de software moderno ya no es humano-contra-teclado. Es un ecosistema de agentes de IA trabajando en paralelo — cada uno con sus propios logs, contadores de tokens y trazas de razonamiento, todos encerrados en silos separados.

Cuando Claude Code se queda atrapado en un bucle, tus otros agentes no lo saben. Cuando gastas tokens en cuatro proveedores, no puedes ver qué commit lo justificó. Cuando tu equipo usa diferentes herramientas de IA en el mismo repositorio, nadie tiene la imagen completa.

**MoolMesh congrega lo que está disperso.** Auto-descubre sesiones de todos los agentes de programación con IA principales, las normaliza en una única base de datos consultable y expone ese estado tanto a humanos (vía dashboard) como a máquinas (vía MCP).

Lee nuestra [Filosofía](https://github.com/fmicalizzi/moolmesh/blob/main/PHILOSOPHY.md) para entender el doble axioma detrás de MoolMesh: **Human-First y Agent-First**.

---

## Qué obtienes

Cuatro vistas en una sola pestaña del navegador:

| Vista | Qué muestra |
|-------|-------------|
| **AI Sessions** | Feed de eventos en vivo de todos los agentes — mensajes, llamadas a herramientas, uso de tokens, modelos |
| **Analytics** | Consumo de tokens por proveedor, actividad por hora, herramientas más usadas, proyectos principales |
| **Project Pulse** | Kanban de PRs, lista de issues, milestones, tablero de GitHub Projects v2 |
| **Code Timeline** | Feed de commits, estadisticas por autor, archivos calientes, resumenes diarios/semanales |

Además, un **servidor MCP** que permite a otros agentes de IA consultar los datos de sesión programáticamente — habilitando supervisión y orquestación entre agentes.

---

## Cómo se ve

Todo corre en tu máquina; nada se envía a ningún lado.

| Qué | Qué ves | Dónde mirarlo |
|-----|---------|---------------|
| **Dashboard** | Las cuatro vistas de arriba, en vivo (Server-Sent Events) | `mool daemon start`, después <http://localhost:5200> ([Iniciar](#iniciar)) |
| **Tmux** | Cada pane de tmux, local o en tus hosts SSH, con estado de dos ejes (actividad + atención), ámbar de la regla A con vencimiento de revisión, `@mool-role` opcional, su forma por categoría, una frase corta del LLM (local u opt-in en la nube), mapeo de agentes exacto/probable, un panel de actividad en vivo redimensionable, un tablero de atención, columnas y densidad por navegador, atajos de teclado, búsqueda y enlaces directos, y su cola redactada al hacer clic | La vista `/tmux` (`[tmux] enabled = true`), `mool tmux serve` o `mool tmux demo` ([Observador de tmux](#observador-de-tmux)) |
| **Portfolio** | Cada workspace que tocaron tus agentes, el sistema de archivos o git, los más activos primero, con candidatos a entrega (un candidato, nunca un hecho) | La vista `/portfolio` del dashboard, o `mool workspace portfolio` ([Workspace](#workspace-observar-el-trabajo-no-sólo-las-sesiones)) |
| **CLI `mool`** | Sesiones, transcripciones, repos, snapshots y JSON para scripts y agentes | `mool --help`, `mool <comando> --help` ([Referencia del CLI](#referencia-del-cli)) |
| **MCP** | Los mismos datos como herramientas para otros agentes (solo lectura) | `mool mcp setup claude-code` (u otro destino) ([Servidor MCP](#servidor-mcp-api-inter-agentes)) |
| **Digests** | Narrativas diarias y semanales por repo | La vista Code Timeline ([Resúmenes narrativos](#resúmenes-narrativos-digests)) |
| **Reportes por lotes** | Reportes de análisis en Markdown | `mool report auto`, escritos en `~/.moolmesh/reports/` ([Reportes por lotes](#reportes-por-lotes)) |
| **Exports para mool-ops** | JSON versionado de la entrega de un repo y del esfuerzo de un dispositivo | `mool snapshot export`, `mool effort export` ([Relación con mool-ops](#relación-con-mool-ops)) |

---

## Inicio rápido

### Instalar

**Requiere Python 3.11 o superior.** MoolMesh usa `match/case`, `tomllib` y otras funcionalidades que no existen en versiones anteriores. Python 3.10 llegó a fin de vida en octubre 2026.

```bash
# Recomendado — instalación aislada, comando global
pipx install moolmesh

# O con pip (dentro de un entorno virtual)
pip install moolmesh
```

> **Nota:** En Linux moderno (Ubuntu 22.04+, Debian 12+, Fedora 38+),
> `pip install` fuera de un entorno virtual está bloqueado por
> [PEP 668](https://peps.python.org/pep-0668/). Usa `pipx` en su lugar,
> o crea un venv primero:
> ```bash
> python3 -m venv ~/.venvs/moolmesh && source ~/.venvs/moolmesh/bin/activate
> pip install moolmesh
> ```

### Windows

```powershell
# Recomendado — maneja PATH y dependencias automáticamente
uv tool install moolmesh

# Alternativa
pipx install moolmesh

# O con pip (puede requerir agregar Scripts al PATH)
pip install moolmesh
```

Si `mool` no se encuentra después de instalar con pip, agrega el directorio Scripts a tu PATH:

```powershell
pip show -f moolmesh | findstr Scripts
$env:PATH += ";C:\Users\TuUsuario\AppData\Local\...\Scripts"
```

### Iniciar

```bash
# Primer plano (bloquea la terminal)
mool dashboard

# Daemon en background (recomendado — sigue corriendo al cerrar la terminal)
mool daemon start
# → abrir http://localhost:5200
```

El daemon funciona en todas las plataformas (macOS, Linux, Windows). Usá `mool daemon stop` para detenerlo y `mool daemon status` para verificarlo (sale con código 1 si un watcher está degradado). El daemon registra su host/puerto real junto al pidfile, así `mool status` y `mool doctor` consultan el puerto real (también tras `mool daemon start --port P`) y sólo aceptan `/health` cuando su `pid` coincide con el pidfile.

`mool daemon stop` vuelve sólo cuando el proceso terminó; a los 30 s informa "still shutting down (PID N)" y sale con código 1. `mool daemon start`/`restart` esperan a un daemon que todavía se está apagando y a uno que todavía está arrancando (por ejemplo, mientras una migración respalda una base: un aviso único `starting (migrating databases?) …` pasados 10 s, hasta 180 s), así que un stop seguido de un start nunca lo deja caído.

Eso es todo. MoolMesh auto-descubre tus sesiones de IA inmediatamente. No requiere configuración.

> **Ejecutar desde el código fuente:**
> ```bash
> git clone https://github.com/fmicalizzi/moolmesh.git
> cd moolmesh
>
> # macOS / Linux
> python3 -m venv .venv && source .venv/bin/activate
>
> # Windows (PowerShell)
> python -m venv .venv; .venv\Scripts\Activate.ps1
>
> pip install -e ".[dev]"
> mool dashboard
> ```

### Arrancar al iniciar sesión

`mool daemon start` no sobrevive a un reinicio. Para que el daemon vuelva solo,
registralo en el supervisor del sistema (opt-in: no se instala nada por defecto):

```bash
mool daemon install            # registra y arranca ya (localhost:5200)
mool daemon install --host 0.0.0.0 --port 5200
mool daemon install --dry-run  # muestra el archivo y los comandos, no cambia nada
mool daemon uninstall          # borra exactamente lo que creó install
```

| SO | Mecanismo | Archivo |
|----|-----------|---------|
| macOS | LaunchAgent, label `dev.moolmesh.daemon` (`launchctl bootstrap gui/<uid>`; si falla, `load -w`) | `~/Library/LaunchAgents/dev.moolmesh.daemon.plist` |
| Linux | unit de systemd `--user` (`Restart=on-failure`, logs en `journalctl --user -u moolmesh.service`) | `~/.config/systemd/user/moolmesh.service` |
| Windows | tarea `MoolMesh` del Programador de tareas al iniciar sesión, con `pythonw.exe` (sin consola) | registro en `~/.moolmesh/autostart-task.json` |

- El proceso supervisado corre siempre `python -m hub.cli daemon start --foreground`
  con el intérprete desde el que instalaste y el `PATH` del momento de instalar
  (launchd y systemd arrancan con uno mínimo; sin `gh` el sync de GitHub se
  queda sin token). ¿Reinstalaste o moviste MoolMesh? Corré `mool daemon install`
  de nuevo — `mool doctor` marca un registro cuyo intérprete ya no existe.
- Con el autoarranque instalado, `mool daemon start|stop|restart` pasan por el
  supervisor (`systemctl --user …`, `launchctl kickstart/kill`, `schtasks /Run`):
  nunca queda un segundo daemon al lado del supervisado.
- `install` nunca pisa un archivo que no creó (por ejemplo una `moolmesh.service`
  escrita a mano): sale con código 1 y muestra el diff. `--force` lo reemplaza
  después de guardar una copia `.bak-<fecha>` (en launchd la copia va a `~/.moolmesh/`).
- **Linux:** sin *linger* una unit de usuario solo arranca cuando iniciás sesión.
  `install` consulta `loginctl show-user "$USER" -p Linger` y, si está apagado,
  te indica `loginctl enable-linger "$USER"` (nunca lo ejecuta por vos).

**Datos viejos.** Las tools MCP que leen el portafolio (`get_portfolio_grouped`,
`get_portfolio_production`) y `get_server_info` traen un bloque `freshness` —
`daemon_running`, `last_git_sync_at`, `last_github_sync_at`, `repos_stale`,
`last_ingest_at`, `data_age_seconds`, `stale` — y `stale: true` arriba cuando el
daemon no corre o el último sync de git / API de GitHub es más viejo que
`[daemon] stale_after_minutes` (default 60) en `~/.moolmesh/config.toml`. En ese
caso el dashboard muestra un banner en todas las páginas y `mool doctor` imprime
una línea de frescura. `daemon.log` rota a `daemon.log.1` al pasar los 10 MB.

**Límites de almacenamiento.** El texto completo que se guarda por evento (la
salida de una herramienta, un mensaje largo) se recorta a
`[daemon] full_text_max_chars` caracteres (default 256000; `0` = sin tope): por
encima, MoolMesh guarda el principio y el final alrededor de una marca
`[… N caracteres omitidos por MoolMesh …]`, así una salida de 20 MB ya no puede
inflar `events.db`. El tope aplica a filas nuevas; el texto guardado antes queda
como está.

**La historia es historia por cualquier camino.** Un evento cuya hora propia es
anterior a la ventana en vivo de 12 h cuando MoolMesh lo lee por primera vez se
guarda como historia (`events.historical = 1`), venga del watcher en vivo, de la
recuperación al arrancar o de `mool backfill`: la primera lectura de una base de
OpenCode o Cursor (meses de sesiones) ya no inunda el feed en vivo ni el SSE, y
las líneas que una sesión de Claude retomada repite con sus fechas originales
quedan fuera de "recientes"; sus mensajes nuevos son en vivo como siempre.

**Respaldos.** Antes de reescribir filas existentes, las migraciones y
`mool backfill --reparse` copian la base a `~/.moolmesh/backups/`; sólo se
conservan las 5 copias más nuevas de `events-*` y las 5 de `workspace-*` (las más
viejas se borran después de cada respaldo nuevo, nunca la que se acaba de hacer).

**Día local.** Los digests, el rollup de workspaces y `get_portfolio_production`
comparten una sola definición de "qué día": la zona de `[user] timezone` (nombre
IANA como `"America/Costa_Rica"`; sin definir = la zona del sistema; un nombre
desconocido cae a la zona del sistema con un aviso en el log). Un PR mergeado a
las 01:00 UTC aparece en el digest del día anterior a UTC-6.
`get_portfolio_production(days)` devuelve `merged_prs_window` y
`closed_issues_window` (mergeado / cerrado en un día local de la ventana) junto a
los totales históricos `merged_prs` y `closed_issues`.

**Días trabajados.** La tira de producción cuenta una sesión en cada día local en
que tuvo eventos en un proyecto, no sólo en el último: una sesión retomada
durante tres días enciende tres días. Cada día cuenta sesiones distintas;
`sessions` cuenta sesiones distintas en la ventana (nunca la suma de los días) y
`active_days` los días distintos. Los días viven en `workspace.db`
(`edge_active_days`). La primera pasada del daemon después de actualizar los
llena desde `events.db`, tras un respaldo de `workspace.db`; cambiar
`[user] timezone` los recalcula igual. Una sesión cuyos eventos ya no están en
`events.db` se fecha por su último evento, como antes.

**Producción sólo con GitHub (cambio 9).** Los repos seguidos que tienen datos
cacheados de GitHub (issues o PRs, mergeados o no) aparecen en
`get_portfolio_production` (MCP y `/api/workspace/portfolio/production`) aunque
no tengan sesiones locales de agentes: el esfuerzo es `0`, el outcome
(`merged_prs`, `closed_issues`, `open_issues` y los conteos de la ventana) es el
valor real cacheado y la fila trae `sessions_measurable: false` con
`sessions_basis: "no_local_sessions"` — nunca un cero silencioso. También
funciona en contenedores `github_only`, donde `workspace.db` no tiene sesiones o
no existe. Las filas de proyectos que sí tienen sesiones locales no cambian (sin
claves nuevas). Con `[team] per_contributor = true` esas filas traen el mismo
desglose `contributors` / `contributors_bots`.

Las vistas del rollup (`get_portfolio`, `get_portfolio_grouped` y su nivel de
clientes, `mool workspace portfolio`, las filas de `/portfolio`) traen las
mismas cifras junto a los toques, de forma aditiva: `sessions_worked` (sesiones
distintas) y `days_worked` (días locales distintos) en la ventana — un cliente
une las sesiones y días de sus proyectos, así que una sesión compartida por dos
proyectos cuenta una vez. `days_worked_basis` dice de dónde salen:
`edge_active_days`, o `rollup` si la tabla falta o está en otra zona (entonces
`days_worked` es `active_days` y `sessions_worked` es `null`).
`session_touches` y `active_days` no cambian de significado. La CLI muestra
`Nd (Nd/Mses worked)`.

**Worktrees borrados.** El trabajo hecho en un worktree de git sigue contando
para su repo después de borrar el worktree. MoolMesh registra cada raíz git que
ve en disco (`known_git_roots` en `workspace.db`; un worktree vinculado registra
también su checkout principal), y un directorio bajo una raíz registrada que ya
no existe conserva esa identidad en vez de aparecer como un proyecto suelto sin
repo. Una sesión que tocó el checkout y un worktree cuenta una vez para el
proyecto. La primera pasada del daemon después de actualizar, tras un respaldo
de `workspace.db`, conserva lo que ya estaba atribuido a un repo y repliega los
worktrees borrados de los que hay evidencia — la entrada del propio repo en
`.git/worktrees` o un `git worktree add` que una sesión corrió desde el repo —,
nunca por el nombre de una carpeta: una carpeta borrada sin esa evidencia queda
como está. Los conteos van a `hub.log`.
Un `git worktree add` cuenta solo por su comando completo: cada proveedor cuya
llamada de herramienta trae el comando (Claude, Codex, Qwen, OpenCode, Pi,
Antigravity) lo guarda entero en `events.db` cuando la llamada de shell agrega
un worktree, así que un worktree creado y borrado entre dos pasadas igual se
pliega en su repo. Para la historia anterior, una pasada más después de
actualizar —también tras un respaldo de `workspace.db`, y reanudable— lee los
comandos de los propios archivos de sesión de los agentes (solo lectura; solo se
procesan los archivos que mencionan `worktree`). Un comando cuya ruta usa una
variable, o que va con un pipe, no cuenta, y una evidencia que nombra dos repos
para la misma ruta no pliega nada. No hace falta tocar la configuración;
`project_aliases` sigue siendo el respaldo manual para la historia sin
evidencia. El scratchpad de una sesión que corrió dentro de un worktree borrado
también se pliega en el repo del worktree.

**Identidades viejas, sin configurar.** Una fila histórica `git_root` cuyo
mismo path hoy resuelve a un remoto de git — registrado en `known_git_roots`
(incluido el repo de un worktree vinculado), en un workspace `git_remote` del
mismo path, o en disco hoy — se pliega en ese proyecto `git_remote` al
clasificar, así un worktree cuenta para su repo aunque su fila vieja no tuviera
remoto; un path reclamado por dos remotos distintos es ambiguo y no se pliega
nunca. Una fila `path_hash` cuyo directorio ya no existe resuelve por esa misma
memoria de identidad. Las raíces de sistema (`/etc`, `/usr`, `/var`, `/bin`,
`/sbin`) nunca son proyectos para anclas `path_hash` ni `git_root` aunque
tengan un `.git` (un checkout `git_remote` bajo `/var` o `/usr` conserva su
repo), y `reference_containers` también aplica dentro del colapso de harness
(una sesión cuyo cwd real cae dentro de un contenedor de referencia es
`reference`, nunca un proyecto sintético). `_` y `-` **no** se fusionan:
`acme/widget-services` y `acme/widget_services` siguen siendo dos proyectos. La
clasificación es sólo de lectura: no reescribe `workspaces`, `workspace_rollup`,
las atribuciones ni `known_git_roots` (la pasada pendiente de recuperación de
worktrees sí puede registrar worktrees borrados en `known_git_roots`).
Desactivar la constante interna `FOLD_STALE_GIT_ROOTS = False` en
`hub/cache/portfolio_classifier.py` apaga todos estos arreglos (plegado, rutas
de sistema, memoria de identidad en `path_hash` y `reference_containers` en el
colapso de harness) y al reclasificar restaura la clasificación anterior.

**Scratchpads de agentes y repos descartables.** El scratchpad de un agente se
pliega en el proyecto de la sesión que lo usó, en macOS
(`/private/tmp/claude-<uid>/…`), en Linux (`/tmp/claude-<uid>/…`) o bajo otra
raíz temporal (`$TMPDIR`): cuenta la forma
`<tmp>/claude-<uid>/<cwd-codificado>/<uuid-de-sesión>/`. Las demás carpetas del
harness bajo `<tmp>/claude-<uid>/` son herramientas, nunca un proyecto. Un repo
git sin remoto que un agente creó (`git init`) en un scratchpad se pliega igual
en el proyecto de la sesión, y uno bajo una raíz temporal del sistema (`/tmp`,
`/private/tmp`, `/var`, `/private/var`, `/usr`) se muestra como carpeta temporal
en vez de proyecto. Un repo con remoto se identifica por ese remoto y sigue
siendo su proyecto donde sea que se haya clonado. No hay nada que configurar; la
siguiente pasada de clasificación lo aplica.

---

## Actualizar

```bash
pipx upgrade moolmesh --pip-args=--no-cache-dir         # pipx (recomendado)
uv tool upgrade moolmesh --no-cache                      # uv tool
python -m pip install --upgrade --no-cache-dir moolmesh  # pip dentro de un entorno virtual

mool daemon restart                                      # corre la versión nueva
```

`--no-cache-dir` / `--no-cache` omiten la caché local: justo después de un
release, un wheel cacheado (o un mirror atrasado) puede hacer que la
actualización resuelva la versión anterior. Con un gestor como Scoop, usá su
propia actualización (`scoop update moolmesh`).

Después **reiniciá las sesiones de agentes abiertas** (o sus servidores MCP) para
que carguen el código nuevo. Cada sesión de agente mantiene vivo su propio
`hub.mcp_server` hasta que se cierra, así que sigue sirviendo la versión vieja
después de actualizar y de `mool daemon restart`; `mool doctor` lista los que
corren código viejo.

**Al actualizar a 1.44:** no hay migración. `[[tmux.llm_servers]]` suma `headers`, `session_header`/`session_prefix` y `thinking_kwargs`, todos opcionales; los servidores de nube (no locales) ya no reciben `chat_template_kwargs` por defecto y los locales o de la tailnet lo siguen recibiendo. Usar `session_header` crea un archivo de sal 0600 en `~/.moolmesh/llm-session-salt`.

**Al actualizar a 1.43:** `mool daemon restart` (y `mool tmux serve` si lo usás) aplica una migración aditiva a la tabla `summaries` de `tmux.db` (columnas nuevas; las filas existentes se conservan y la 1.42 sigue leyendo la base migrada). `/api/tmux` sólo suma campos opcionales de ventana (`summary_updated_at`, `summary_revision`, `summary_pane_ids`, `summary_bullets`, `summary_full`, `summary_pending`, `summary_error`, `highlights`) y `role_label` en los panes; `version` sigue en `1`. El Portfolio puede mostrar menos proyectos porque pliega claves duplicadas en una (los totales no cambian). Con `privacy = own` u `off`, `mool tmux status` en su barrido único ahora oculta lo que oculta la vista en vez de aplicar siempre la denylist compartida. Opciones nuevas de `[tmux]` con sus valores por defecto: `privacy_match = "substring"` (se recorta y pasa a minúsculas), `summary_debounce_s = 15.0`, `summary_max_concurrent = 2`, `summary_max_per_minute = 12`.

**Al actualizar a 1.42:** no hay migración ni cambia nada en lo que ya corre;
`mool digest export` es un comando nuevo y de solo lectura.

**Al actualizar a 1.41:** no hay migración. Si usás un proveedor `[llm]`
externo (Ollama Cloud, OpenRouter, OpenAI…), los prompts de los digests ahora
le llegan con los nombres de repo, owner, branches, paths y títulos
enmascarados aunque `hide_project_names` esté apagado; los nombres reales van
solo al nuevo proveedor local `qwen_local`. Para completar narrativas L3
pasadas, mirá `mool digest backfill`.

**Al actualizar a 1.40:** el primer arranque aplica las migraciones 9–14 de
`github.db` (aditivas e instantáneas; la 1.39.1 sigue leyendo la base migrada).
Los nuevos datos de coordinación están apagados por defecto, así que no se pide
nada nuevo hasta que pongas `[github] board_fields`, `references` o
`status_history` en `true`
([`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md)).

**Si venís de 1.38.0:** corré `mool daemon restart` (y `mool tmux serve` si lo
usás). `/api/tmux` ahora acepta filtros y responde `400` a parámetros
desconocidos; un cliente que agregaba parámetros propios (por ejemplo, para
evitar la caché) tiene que sacarlos. El documento solo suma `schema_url`.

**Si venís de 1.37.1:** corré `mool daemon restart` (y `mool tmux serve` si lo
usás) y recargá `/tmux`. Las nuevas opciones de vista, columnas y densidad se
guardan por navegador y arrancan con la disposición de antes; no hace falta nada
más.

**Si venís de 1.37.0:** corré `mool daemon restart` (y `mool tmux serve` si lo
usás). Si abrís el dashboard o el servidor de tmux por un nombre que no es
local (un nombre de tailnet, una IP de LAN o el host de un proxy inverso),
agregalo a `[dashboard] allowed_hosts` en `config.toml` o cada pedido responde
`421`. La API ya no manda cabeceras CORS: una página de otro origen ya no puede
leerla, así que usá el dashboard desde su propio origen. `/api/generate-reports`
sólo acepta `POST` (con un objeto JSON como `{}`), y `mool doctor` ahora sale
con `1` cuando falla un chequeo (los avisos siguen saliendo con `0`).

**Qué hace una actualización por su cuenta.** Una migración que reescribe filas
existentes primero copia la base a `~/.moolmesh/backups/` (se conservan las 5
copias más nuevas de `events-*` y las 5 de `workspace-*`), y cada migración
aplicada queda en el log (`Migration N applied: …`): en `daemon.log`, o en
`hub.log` si la aplicó la CLI o un servidor MCP. Un primer arranque ocupado con
ese respaldo puede tardar; `daemon start`/`restart` lo esperan (ver
[Iniciar](#iniciar)). Las notas de actualización de cada versión están en
[CHANGELOG.md](https://github.com/fmicalizzi/moolmesh/blob/main/CHANGELOG.md).

**Si venís de 1.36.x, observador de tmux:** el observador sigue **apagado por defecto**. Encendelo con `[tmux] enabled = true` en `config.toml` y corré `mool daemon restart` (sin LLM igual funciona con frases programáticas). El archivo de patrones `~/.moolmesh/tmux-patterns.toml` es opcional. Un servidor LLM en la nube es **opt-in**: recibe contenido redactado de los panes fuera de esta máquina, lo que contradice el zero-cloud por defecto, y el servicio registra un aviso al arrancar. Las sesiones de agentes abiertas mantienen su servidor MCP viejo hasta reiniciarse, así que reiniciá las sesiones abiertas para cargar el código nuevo. La demo de tmux es `mool tmux demo` (se borra con `mool tmux demo --stop`).

**Si venís de una versión anterior** — sólo lo que todavía requiere una acción.
Cada punto aplica si la versión *desde* la que actualizás es anterior a la
indicada:

- **Anterior a 1.26.2:** los servidores MCP iniciados por 1.26.1 o anteriores no
  pueden avisar que están desactualizados, así que `mool doctor` no los lista.
  Reiniciá una vez todas las sesiones de agentes abiertas.
- **Anterior a 1.27.2:** `mool daemon start` no sobrevive a un reinicio.
  Registrá el daemon con `mool daemon install` (ver
  [Arrancar al iniciar sesión](#arrancar-al-iniciar-sesión)), desde la
  instalación de pipx / uv tool, no desde un virtualenv de desarrollo.
- **Anterior a 1.28.0, usuarios de OpenCode:** corré
  `mool backfill --reparse opencode` (una simulación que no escribe nada) y
  luego `mool backfill --reparse opencode --yes` (antes se respalda events.db).
  Recupera las respuestas, el razonamiento y el detalle de herramientas que las
  versiones anteriores guardaron sin texto, y vuelve a guardar los eventos de
  OpenCode con los timestamps UTC (y las huellas) que introdujo 1.28.0.
- **Anterior a 1.28.1:** los respaldos ahora se podan solos a los 5 más nuevos de
  cada tipo; copiá aparte cualquier respaldo viejo de `~/.moolmesh/backups/` que
  quieras conservar. Los archivos `-wal` / `-shm` vacíos que versiones anteriores
  dejaron junto a la base de un proveedor no se borran; borralos a mano con el
  proveedor cerrado.
- **Anterior a 1.29.0:** las PRs cacheadas antes de actualizar obtienen sus stats
  con `mool repo backfill-pr-stats --all-registered` (200 PRs por corrida; volvé
  a correrlo para continuar).
- **Anterior a 1.35.0, usuarios de Antigravity de escritorio / IDE:** corré
  `mool backfill` para traer la historia más vieja que la ventana de recuperación
  al arrancar.

**Volver a una versión anterior** no está soportado una vez que una versión más
nueva migró tus bases. En particular, las versiones anteriores a 1.30.0 leen los
repos `kind = "remote"` y `kind = "board"` como repos de código: no vuelvas atrás
con repos así registrados.

**Windows:** un daemon en ejecución puede bloquear archivos dentro del venv de
pipx y hacer que `pipx upgrade` falle o se aplique a medias: detenelo antes
(`mool daemon stop`), actualizá y luego `mool daemon start`.

---

## Instalación en producción

Para acceso global (ejecutar `mool` desde cualquier directorio):

```bash
# Recomendado — venv aislado, binario global
pipx install moolmesh

# O con pip (requiere venv en Python moderno)
pip install moolmesh
```

### Servicio systemd (Linux)

`mool daemon install` (ver [Arrancar al iniciar sesión](#arrancar-al-iniciar-sesión)) escribe y administra esta unit por vos; la unit manual de abajo sigue siendo válida.

`mool daemon start` funciona como punto de entrada en primer plano — MoolMesh auto-detecta systemd y se saltea el double-fork:

```ini
# ~/.config/systemd/user/moolmesh.service
[Unit]
Description=MoolMesh Dashboard
After=network.target

[Service]
Type=simple
ExecStart=%h/.local/bin/mool daemon start --port 5200
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now moolmesh
systemctl --user status moolmesh
```

> **Por qué `Restart=always`:** según `systemd.service(5)`, `SIGHUP`, `SIGINT`, `SIGTERM` y `SIGPIPE` cuentan como una salida *limpia*, y `Restart=on-failure` sólo revive salidas distintas de cero o señales no limpias. Así que con `Restart=on-failure` un `kill -TERM` — incluido un `mool daemon stop` desde afuera — nunca se reviviría, sea cual sea el código de salida. `Restart=always` revive el dashboard después de cualquier salida; `systemctl --user stop moolmesh` igual lo detiene para siempre, porque systemd nunca reinicia un servicio que detuvo él mismo.
>
> `Restart=on-failure` sigue siendo una opción válida si sólo querés revivir fallas reales: `mool daemon start`/`mool dashboard` salen con código 1 cuando no pueden arrancar (puerto ocupado, otro MoolMesh en el puerto), y una ejecución supervisada nunca se muda en silencio al puerto siguiente. Pero un proceso terminado queda caído hasta que lo arranques de nuevo.
>
> **Nota:** `mool daemon start` auto-detecta systemd (`$INVOCATION_ID`) y se queda en primer plano, así `Type=simple` funciona correctamente. Fuera de systemd hace double-fork como siempre; `--foreground` fuerza el mismo comportamiento sin la marca de entorno. Bajo systemd, usá `systemctl --user stop/restart moolmesh` en lugar de `mool daemon stop/restart` — MoolMesh avisa, pero no puede reiniciar la unit por vos.

### Contenedor (Docker)

Se incluye una imagen oficial chica (`Dockerfile` + `.dockerignore`, base
`python:3.12-slim`, usuario sin privilegios, `HOME=/data` como volumen,
`EXPOSE 5200` sólo como documentación). Instala MoolMesh desde el código fuente
sin dependencias y corre `mool daemon start --host 0.0.0.0 --port 5200` en
primer plano; la detección de contenedor (`/.dockerenv`, `/run/.containerenv`,
`container=`, o `MOOLMESH_FOREGROUND=1`) hace que `docker stop` sea un SIGTERM
limpio en menos de un segundo. `/health` es `healthy` sin carpetas locales de
agentes; poné `MOOLMESH_GITHUB_ONLY=1` (o `[daemon] github_only = true`) para
saltear explícitamente los watchers locales. Los secretos pueden venir de
archivos con la convención `*_FILE` (`GITHUB_TOKEN_FILE`, `LLM_API_KEY_FILE`,
…) y nunca se loguean. Construcción, ejecución sin publicar puertos,
persistencia y un ejemplo de Compose neutro están en
[`docs/CONTAINER.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/CONTAINER.es.md)
(English: [`docs/CONTAINER.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/CONTAINER.md)).

---

## Agentes soportados

| Proveedor | Fuente de sesión | Formato |
|-----------|-----------------|---------|
| **Claude Code** | `~/.claude/projects/` | JSONL por sesión + logs de subagentes |
| **Codex (GPT-5)** | `~/.codex/sessions/` + `state_5.sqlite` | Rollout JSONL + metadatos SQLite |
| **Qwen CLI** | `~/.qwen/projects/` | JSONL por chat |
| **OpenCode** | `~/.local/share/opencode/opencode.db` | SQLite (sesion → mensaje → parte) |
| **Cursor** | `~/Library/Application Support/Cursor/User/` (macOS) | SQLite (`state.vscdb` clave-valor: bubbles del composer) |
| **Pi** | `~/.pi/agent/sessions/` (`$PI_CODING_AGENT_DIR`) | Árbol de sesión JSONL por sesión |
| **Antigravity** (CLI, app de escritorio / IDE) | `~/.gemini/antigravity-cli/` (`$ANTIGRAVITY_APP_DATA_DIR`) y `~/.gemini/antigravity/` | JSONL de transcript por conversación + índice SQLite de sesiones (solo lectura) |

Las sesiones se auto-descubren al iniciar. Sin configuración, sin claves API, sin servicios en la nube.

---

## Integración con Git y GitHub

Registra un repositorio git para desbloquear Project Pulse y Code Timeline:

```bash
cd /path/to/your/repo
mool repo add                            # Registra el directorio actual
mool repo add --remote acme/widgets      # Sin clon: sólo issues, PRs y stats de PR
mool repo add --owner acme --dry-run     # Todos los repos de una org o cuenta, como remotos
```

Esto ingesta el historial de commits y comienza a consultar GitHub para issues, PRs, milestones y Projects v2.

```bash
mool repo list                           # Mostrar repos registrados
mool repo remove                         # Desregistrar el repo actual
mool repo sync --all                     # Re-ingestar historial completo
mool repo backfill-pr-stats --all-registered --limit 200   # +/-, archivos e issues cerradas de PRs viejas
mool repo backfill-issue-events --all-registered --limit 100   # timeline: historial de cerrado/reapertura/estado de Project
```

Todos los subcomandos de `repo` usan el directorio actual cuando no se especifica una ruta.

**Stats por PR:** el poll de GitHub guarda también, para cada PR nueva o actualizada, sus líneas agregadas y borradas, los archivos cambiados y las issues que cierra (`closingIssuesReferences`, calificadas como `owner/repo#n` — una PR puede cerrar issues de otro repo). Una llamada GraphQL cubre hasta 25 PRs, con un tope de 50 PRs por poll; si la llamada falla, el sync sigue y la PR queda sin stats. Las PRs cacheadas antes del upgrade (o que pasaron el tope) se completan con `mool repo backfill-pr-stats [PATH | --all-registered] [--limit N]` — acotado y reanudable: solo pide las PRs que todavía no tienen stats. El pipeline de PRs del dashboard (`/api/github/prs`) incluye `additions`, `deletions`, `changed_files` y `closes`; `/api/github/issues` lista sólo issues (`is_pull_request = 0`), nunca PRs.

**MoolMesh como fuente de datos de coordinación:** más allá del dashboard, MoolMesh guarda un dataset local de coordinación de sólo lectura en `github.db` y lo expone a consumidores externos (por ejemplo un centinela que corre en otro lado) mediante `mool activity export` (`activity.v1` 1.1) y las herramientas MCP de sólo lectura, bajo el contrato `coordination.v1` 1.1 ([`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md)). Todo lo que gasta cuota o disco extra de GitHub está **apagado por defecto** en `[github]`: un usuario OSS con la config por defecto pide a GitHub lo mismo o menos que en la 1.39.1 (el poll de Projects se queda en la lectura lite de 1.39.1: tableros vinculados al repo, `Status`, `first: 10`; sin tableros por dueño, comentarios, referencias, timeline ni backfill de historial). Se prende por función: `board_fields = true` (tableros Projects v2 completos con campos tipados, tableros por dueño, `content_repo` y poda), `references = true` (referencias de título/cuerpo/comentarios, poll de comentarios, jerarquía padre/sub-issue y backfill de `repo sync --all`) y `status_history = true` (timeline REST, historial de estados de Projects por GraphQL, diffs de campos de opción y el flujo manual `mool repo backfill-issue-events`). `remote_commits = true` sigue siendo opt-in también. El costo por opción está en [`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md).

**Datos de coordinación ([`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md), contrato `coordination.v1` 1.1, migraciones 9, 10, 11, 12, 13 y 14 de github.db, aditivas; **opt-in con `board_fields`, `references` y `status_history`**):** con `[github] board_fields = true`, cada tarjeta de Projects v2 guarda todos sus campos con su tipo — single select, iteration, date, number y text — con las fechas aparte; `projectsV2` y `fieldValues` se paginan, las tarjetas quitadas de un tablero desaparecen en la lectura siguiente (una lectura fallida o incompleta conserva el tablero, y las tarjetas viejas con `project_id IS NULL` se podan sólo tras leer completos todos los proyectos), y un proyecto se puede buscar por dueño (organización o usuario) y número; los Projects v2 de un dueño de repo se descubren con `organization.projectsV2`/`user.projectsV2` aunque no estén vinculados a ningún repo (adjuntos al repo hogar del dueño, tarjetas leídas una vez por ciclo), y cada tarjeta guarda/exporta su `content_repo`. El poll de Projects es el mayor consumidor de GraphQL: las listas de proyectos vinculados a cada repo y por dueño se cachean 10 minutos (`REPO_PROJECTS_TTL`/`OWNER_PROJECTS_TTL`; una lista fallida se reintenta a los 60 s), las tarjetas de cada tablero se leen una vez por ciclo entre todos los repos vinculados (se guardan en cada repo vinculado y sólo la copia hogar emite eventos `diff`), los tableros sin cambios se saltan con un chequeo en lote de 1 punto de `ProjectV2.updatedAt` (`GitHubClient.get_projects_updated_at`, verificado de solo lectura contra GitHub: los movimientos de tarjeta (ediciones de `Status`) lo avanzan; las ediciones de otros campos las cubre la lectura completa cada 30 minutos) y cada 30 minutos se hace una lectura completa (`[github] project_full_refresh_minutes`, 0 la desactiva), con la cadencia del poll en `[github] project_interval_seconds` (60 por defecto). Escenario de 50 repos y 22 tableros: ~7.200 puntos/hora antes (listas cacheadas, 55 páginas de tarjetas cada 60 s) → ~586–610 puntos/hora después (la migración 14 agrega `project_updated_at`); `RATE_LIMIT`/`remaining: 0` se detecta por token y se espera hasta el reinicio. Cada lectura fallida o incompleta del tablero suma `read_failures` con motivo y fecha (`github_projects`, migración 13) conservando las tarjetas anteriores; una lectura completa lo limpia, y `freshness.boards` lo informa sin marcar el repo como incompleto. Con `[github] references = true`, las issues, PRs y comentarios se escanean buscando referencias **antes** de recortar el cuerpo a 500 caracteres: `#n`, `owner/repo#n`, URLs de issues/PR, palabras de cierre (`closes`, `fixes`, `resolves` y sus variantes), códigos externos configurables (`[github] reference_patterns = ["TKT#\\d+", "ACME-\\d+"]` — nada hardcodeado) y vínculos de padre/sub-issue desde la API; viven en `github_references` con su tipo y origen (título, cuerpo, comentario, api). La marca de jerarquía drena más de 50 issues entre polls incluso con `304`, `subIssues` pagina más allá de 100, y las issues que GitHub no devuelve (borradas o convertidas) se marcan procesadas (`not_found`) para que no consuman el tope en cada poll. Con `[github] status_history = true`, el historial de estados vive en `github_issue_events` con valor anterior/nuevo, actor, fecha, proyecto y procedencia (`source`): cerrado/reabierto del timeline REST, cambios exactos de `Status` de GraphQL `ProjectV2ItemStatusChangedEvent` cuando GitHub los registra (una lectura fallida queda pendiente para reintentar), y diffs de poll de los campos `single_select`/`iteration` (`source = diff`, hora del poll, sin actor) que capturan los cambios de campos de opción que GitHub ya no escribe en el timeline; los eventos equivalentes se deduplican y los diffs se atribuyen al `content_repo` de la tarjeta; `mool repo backfill-issue-events [PATH | --all-registered] [--missing | --all] [--limit N] [--pause SECONDS]` completa issues y PRs viejas ya cacheadas de forma reanudable, incluido el historial de estados por GraphQL de elementos cuyo timeline REST ya estaba marcado (volver a correrlo tras la migración 12): `--missing` (por defecto) pide los pendientes con movimiento en Projects primero, `--all` relee todos los elementos cacheados empezando por los leídos hace más tiempo y `--pause` dosifica las llamadas; el poll normal lee primero los elementos con un diff de poll de Projects, incluso con `304`. Antes de marcar elementos 404/410 como `gone` (`not_found`) chequea el repo: un repo sin acceso (HTTP 403/404) deja todo pendiente, se reporta una vez y no hace fallar la corrida (exit 0), mientras que otros fallos del chequeo o de elementos salen con 1; las filas `gone` por pérdida de acceso se reintentan cuando el repo vuelve a responder. El dashboard, el MCP, los snapshots de mool-ops y `mool snapshot export` conservan su forma y sus bytes exactos; `mool activity export` funciona en solo lectura incluso sobre un `github.db` anterior a las migraciones de coordinación (los campos de coordinación salen vacíos, sin migrar).

**Export de actividad (`activity.v1` 1.1):** `mool activity export --since AAAA-MM-DD --until AAAA-MM-DD [--repo OWNER/REPO ...] [--reference-sources title,body,comment,api] [--output ARCHIVO] [--allow-incomplete]` imprime un JSON determinístico con las issues y PRs activas en el rango de días locales (`[user] timezone`): estado, fechas, autor, labels, milestone, stats/cierre de PRs; las tarjetas actuales de Projects v2 de sus tableros con todos los campos tipados, únicas en todo el documento por `(project_id, item_id)` y con `content_repo` (todas las tarjetas de los tableros, incluidas las cruzadas — cambio 1); referencias extraídas (cambio 2, filtrables por origen con `--reference-sources`, por defecto todas); e historial de estados (cambio 3: cerrado/reabierto del timeline REST, `ProjectV2ItemStatusChangedEvent` exacto de GraphQL cuando GitHub lo registra, y diffs de poll de campos de opción con `source = diff` y hora del poll; cada evento lleva el `event_key` aditivo de sus campos canónicos mientras `event_id` sigue siendo propio de la fuente), por repo con frescura (si falló la lectura de un tablero, `freshness.boards` y una nota informan cantidad de fallos y motivo sin marcar el repo como incompleto). Códigos de salida `0` ok, `1` repo desconocido/sin datos, `2` argumentos inválidos, `3` período no cubierto por el último sync (se permite con `--allow-incomplete`). Contrato: [`docs/schema/activity.v1.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/activity.v1.es.md) (English: [`activity.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/activity.v1.md)). Sólo lectura de `github.db`, sin llamadas a la API de GitHub; `mool snapshot export`/`snapshot.v1` no cambia.

**Export versionado de snapshots:** `mool snapshot export --repo OWNER/REPO --since AAAA-MM-DD --until AAAA-MM-DD [--format json] [--output ARCHIVO]` imprime el snapshot de un repo para un rango de días locales (`[user] timezone`): issues abiertas y cerradas en el período, totales al corte, PRs mergeadas con sus stats (+/-, archivos, `closes` como `owner/repo#n`) y un campo `freshness` — un contrato estable y documentado ([`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md), `schema_version` `1.0`) para herramientas que se apoyan en MoolMesh. Dos exports del mismo rango son idénticos byte a byte (sin hora de generación en el cuerpo); `--output` escribe de forma atómica. Un rango que el último sync de GitHub del repo no cubre (p. ej. uno que incluye hoy) se rechaza con exit 3 salvo `--allow-incomplete`, que lo marca `freshness.complete = false`. Los agentes obtienen el mismo payload con la herramienta MCP `get_snapshot(repo, since, until, allow_incomplete)`. Sólo lee `github.db` (ninguna llamada nueva a la API) y los repos excluidos responden como no registrados.

**Export de esfuerzo por dispositivo (opt-in):** `mool device init [--label TEXTO]` crea `~/.moolmesh/device.json` (permisos 600: un secreto aleatorio que nunca sale de la máquina, tu etiqueta y un hash del id de la máquina — dejalo fuera de la sincronización de dotfiles). Después `mool effort export --org ORG --timezone IANA --since AAAA-MM-DD --until AAAA-MM-DD --repo OWNER/NAME [--repo …] | --repos-from ARCHIVO [--output ARCHIVO]` escribe, **sólo para los repos listados**, una fila por `(repo, día local, proveedor)` con `sessions` y `touches` ([`docs/schema/effort.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md), `kind` `moolmesh.effort`). Sin lista de repos o sin `device.json` se rechaza; un `device.json` copiado de otra máquina se rechaza hasta `mool device init --reset`. El id de dispositivo del archivo es `HMAC(secreto, org)` — un id distinto por organización. Los repos no listados, `exclude_repos`/`exclude_owners` y las carpetas sin remote no aportan nada (ni fila, ni conteo, ni total). `day` es el día local en `--timezone` (la zona de la organización, no la de esta máquina); `repo_id` es el id numérico de GitHub, así un repo transferido conserva su serie. La medida principal son los días trabajados (`day` distintos); `sessions`/`touches` no se suman entre repos. El encabezado trae `generated_at`, `data_through` y `stale` (el registro del propio daemon no cubre el período); re-exportar un período lo reemplaza. Mismos datos y argumentos dan `rows` idénticas. Sólo lectura, sin llamadas a la API de GitHub, sin identidades de autor. `mool device show [--org ORG]` muestra la etiqueta, el id por org y si el archivo pertenece a esta máquina (nunca el secreto).

**Repos board (backlogs sólo de issues):** un repo que se usa sólo como backlog de issues, sin código, se registra como board — `mool repo add --board acme/backlog` (no hace falta un clon local; también acepta la ruta de un clon). En `config.toml` es `kind = "board"` en su entrada `[[repos]]` (por defecto `"code"`, el comportamiento de siempre; una edición a mano se toma al reiniciar el daemon). Un board no corre `git fetch` ni ingesta commits, sólo el sync de issues de GitHub (las mismas llamadas que cualquier repo — ninguna llamada nueva a la API). El portfolio lo muestra como `board · N abiertas · M cerradas` en vez de "0 entregado" y lo deja fuera del ranking de PR mergeados. Los agentes leen el backlog con la herramienta MCP `get_board_issues(repo, state, label, assignee, min_age_days, max_age_days, days, limit)`: issues filtradas por label, assignee y antigüedad, más las issues abiertas y cerradas en un día local de los últimos `days` días (`[user] timezone`) y el backlog abierto por label. Sirve también para repos de código.

**Repos sólo por remoto (sin clon local):** un repo de código que seguís sólo por GitHub se registra con `mool repo add --remote acme/widgets` — sin clon ni historia git; sus issues, PRs y stats por PR se sincronizan como en cualquier repo de código (`kind = "remote"` en `config.toml`, clave `remote:github.com/acme/widgets`; con `--all` además completa ya todas las issues/PRs). Un board sigue siendo distinto: un board es un backlog, un repo remoto es código cuyas PRs mergeadas son la entrega. Para seguir una organización entera **o una cuenta personal**: `mool repo add --owner acme [--include 'widget*' ...] [--dry-run] [--limit N]` lista sus repos (paginado, hasta `--limit`, 300 por defecto; el listado corta antes si quedan menos de 100 llamadas a la API en la hora) y registra cada uno como remoto; `--dry-run` sólo lista. El portfolio muestra un repo remoto con actividad de GitHub en la ventana como `sin clon` — nunca "0 entregado" por falta de commits; sus PRs mergeadas cuentan como entrega. **La identidad es el id numérico de GitHub** (migración 8 de github.db, columna aditiva `repos.github_id`): el daemon chequea cada repo registrado con un `GET /repos/{owner}/{repo}` cada 6 h como mucho (con ETag, un repo sin cambios es un 304, que no cuenta contra el rate limit; un repo todavía sin id se reintenta cada 10 min), y cuando GitHub responde otro `owner/name` para el mismo id — una transferencia o un rename — se actualizan la fila y la entrada de config existentes, así la serie de issues/PRs conserva su historia; `repo add --remote`/`--owner` con el nombre nuevo renombra en vez de duplicar. `repo remove`, `repo sync` y `get_board_issues` aceptan `owner/repo` para un repo sin clon.

**Cuota REST:** los polls REST de GitHub son condicionales cuando se puede. Los milestones mandan `If-None-Match` con el ETag guardado, así un repo sin cambios responde `304`, no gasta cuota y saltea el upsert (los ETags viven en memoria: el primer poll tras un reinicio es un `200` por repo y luego `304`). El poll de issues/PRs corta la paginación apenas una página llena llega a ítems estrictamente más viejos que el mayor `updated_at` ya visto (ordenado `updated` desc); el backfill completo (`mool repo sync --all`) sigue leyendo todas las páginas. La cadencia se configura en `[github]` de `~/.moolmesh/config.toml`: `issues_interval_seconds` (60 por defecto; antes 15), `milestones_interval_seconds` (por defecto `60`) y `min_remaining` (por defecto `0`, nunca pausa). Con `min_remaining` seteado, una respuesta REST cuyo `X-RateLimit-Remaining` queda bajo el piso pausa las siguientes llamadas REST hasta `X-RateLimit-Reset` (+1 s), una vez por ventana; GraphQL tiene su propia cuota de puntos y no se pausa.

### Token de GitHub

El token se resuelve automáticamente en este orden:

1. `gh auth token` (GitHub CLI — recomendado)
2. Variable de entorno `GITHUB_TOKEN`
3. `~/.moolmesh/config.toml` → `[github] token = "..."`

Para **repos públicos**, no se necesita token — el historial de commits funciona sin acceso a la API de GitHub.

Para **repos privados**, se requiere un token con scope `repo`. La forma más fácil:

```bash
gh auth login                            # Seguir los prompts, seleccionar scope repo
```

Si no tenés GitHub CLI, configurá la variable de entorno o agregalo al config:

```toml
# ~/.moolmesh/config.toml
[github]
token = "ghp_xxxxxxxxxxxxxxxxxxxx"
```

Sin un token válido, `mool repo add` funciona igual — ingesta el historial local de git, pero Project Pulse (issues, PRs, milestones) no tendrá datos de GitHub.

**Tokens por dueño (opt-in):** en `config.toml`, `[github.tokens]` asocia un dueño (organización o usuario) con su propio token, p. ej. `acme = "file:/run/secrets/acme"` o `globex = "env:GLOBEX_TOKEN"`; cada valor puede ser `file:RUTA`, `env:VAR` o un literal. El cliente elige el token según el dueño del repo para las llamadas REST y GraphQL y, si el dueño no tiene uno, cae al token único global de arriba, así que las configuraciones existentes siguen funcionando. Los valores nunca se imprimen ni se loguean; `mool doctor` lista sólo los nombres de dueños que tienen token.

**Secretos por archivo:** toda variable de entorno de secreto acepta una compañera `*_FILE` (`GITHUB_TOKEN_FILE`, `LLM_API_KEY_FILE`, `OPENAI_API_KEY_FILE`, …, y `<NAME>_FILE` para un `key_env` de tmux); `[llm] api_key` y `[github] token` también aceptan `file:`/`env:`. Los valores se leen al ejecutar y nunca se loguean.

**Commits remotos (opt-in, apagado por defecto):** poné `[github] remote_commits = true` para leer los commits de la rama por defecto de los repos `remote` sin clon mediante `GET /repos/{owner}/{repo}/commits` (requiere permiso Contents de lectura en el token). Los commits se guardan en la tabla existente `git_commits`, de forma idempotente (`UNIQUE(repo_id, sha)` + `INSERT OR IGNORE`), y los repos clonados nunca se piden así, por lo que no se duplica nada; sin el flag o el permiso esos repos simplemente no tienen commits. Detalle en [`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md).

**Cadencia y costo del poll de Projects:** `[github] project_interval_seconds` fija cada cuánto se consultan los tableros Projects v2 (60 por defecto); `[github] project_full_refresh_minutes` fija la lectura completa de seguridad de las tarjetas (30 por defecto, 0 la desactiva). Cada tablero se lee una vez por ciclo entre sus repos vinculados; tanto en la lectura lite por defecto como con `board_fields = true` se salta cuando su `updatedAt` en lote no cambió (una consulta de ~1 punto por ciclo para todos los tableros; si falla, se lee como antes) y se refresca en ese intervalo, así que con la config por defecto un tablero sin cambios cuesta ~1 punto por ciclo y 0 páginas de tarjetas (la lectura lite mantiene la query de 1.39.1 cuando lee); los números están en [`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md) §1.

**Cuota REST y daemons sin cosecha:** `[github] issues_interval_seconds` (60 por defecto; antes 15), `[github] milestones_interval_seconds` (60 por defecto) y `[github] min_remaining` (0 por defecto, nunca pausa) ajustan el poll REST. Los milestones usan ETag (`304` no gasta cuota), los polls de issues y comentarios con cambios dejan de paginar al llegar a ítems ya conocidos, y `min_remaining` pausa REST hasta el reinicio cuando `x-ratelimit-remaining` baja de ese valor. Los ETags viven en memoria por repo (un reinicio cuesta un `200` por repo y luego vuelve a `304`; detalle en la doc). `mool dashboard --no-harvest`, `mool daemon start --no-harvest` (también `mool daemon restart --no-harvest`) o `MOOLMESH_NO_HARVEST=1` / `[daemon] no_harvest = true` sirven todas las pantallas y la API desde los datos guardados, sin watchers ni harvesters; `/health` informa `"mode": "no-harvest"`. La cuenta por endpoint está en [`docs/COORDINATION.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/COORDINATION.es.md) §7.

---

## Workspace (observar el trabajo, no sólo las sesiones)

El nombre del directorio de una sesión no es el proyecto en el que trabajó. El **eje Workspace** atribuye cada toque de archivo al proyecto *dueño del archivo* — recupera la imagen real multi-proyecto (M:N) y hace visible una carpeta incluso antes o sin ningún agente (VISION §6).

**Atribuir el trabajo de agentes que ya capturaste** — una pasada de sólo lectura sobre `events.db` que asigna cada `file_path` absoluto a su workspace dueño (escalera de identidad `git-remote → git-root → path-hash`, así sobrevive a renombrar/mover/clonar y funciona incluso sin git):

```bash
mool workspace backfill                  # llena workspace.db (lee events.db en sólo lectura)
mool workspace list                      # workspaces con conteos de sesiones / archivos / toques fs
mool workspace session <session_id>      # qué workspaces tocó una sesión
mool workspace sessions <workspace_key>  # qué sesiones tocaron un workspace
```

**Observar carpetas directamente** — marcá una raíz y MoolMesh vigila sus cambios de archivos, así una carpeta de recolección de materiales, una herramienta que no es CLI (por ejemplo una app de diseño cuya salida sólo se observa por ruta) o un trabajo que no es software se encienden **sin ninguna actividad de agente ni de git**. Estrictamente **opt-in**: sin raíces marcadas, no se observa nada.

```bash
mool workspace root add ~/Projects/campaign --max-depth 4 --exclude drafts
mool workspace root list                 # raíces marcadas
mool workspace root remove ~/Projects/campaign
mool workspace touches <workspace_key>   # toques de filesystem atribuidos a un workspace
```

El watcher es puro stdlib: un escaneo recursivo acotado con un cursor de mtime (sin un watch por archivo), exclusiones por defecto razonables (internos de VCS, carpetas de dependencias, salidas de build, carpetas de sync/caché) y un límite `max_depth`. Todos los toques de ruta van a un **`workspace.db` separado** — el hot path de `events.db` y el stream SSE nunca se tocan. Poné `hide_project_names = true` bajo `[workspace]` en `~/.moolmesh/config.toml` para enmascarar los nombres de carpetas en la superficie visible.

**Ver el portafolio** — todos los toques de ruta se agregan en un **portafolio de toda la máquina** que es *agnóstico a la señal*: un workspace se enciende ya sea que la actividad venga de una sesión, del filesystem o de git. Encima, un **`delivery_candidate`** local marca trabajo probablemente entregado — presentado como *candidato con confianza, nunca como un hecho* (quietud más una segunda señal registrada: el cierre de una sesión, un commit de git o un artefacto nuevo en la raíz; sin entidades en la nube, sin LLM).

```bash
mool workspace rollup                    # (re)construye el rollup del portafolio + corre el detector
mool workspace portfolio                 # workspaces calientes, por señal
mool workspace delivery                  # candidatos de entrega (con confianza + la 2.ª señal)
```

El dashboard suma una vista **`/portfolio`** que se lee al cargar sobre `workspace.db` (el stream SSE no se toca). Los agentes pueden leer todo esto por MCP con las herramientas de workspace de sólo lectura (`list_workspaces`, `get_session_workspaces`, `get_workspace_sessions`, `get_workspace_touches`, `get_portfolio`, `get_workspace_activity`, `get_delivery_candidates`).

**Marca de equipo + orden por config (v1.26)** — todas las claves son opcionales y vacías por defecto:

- `[user] emails = ["you@example.com"]` — tus emails de commit (sin distinguir mayúsculas). Un estado caliente de proyecto sostenido *sólo* por commits de otras personas lleva `team_only` y la UI muestra el chip `· equipo`; las sesiones locales y los toques de filesystem siempre cuentan como tuyos. Nunca se expone nada por persona, y sin emails configurados no se marca nada.
- `[workspace] project_aliases = { "<ruta o clave vieja>" = "<ruta o clave canónica>" }` — pliega una carpeta movida/renombrada (o una ruta interna de contenedor como `/app`) en el proyecto real: su historia, estado y outcome se mueven con ella, y no queda fila de origen. Un destino inexistente sólo avisa.
- `[workspace] reference_containers = ["<ruta>"]` — la carpeta y sus hijas van a la sección "Contenedores / referencia" (nunca proyectos), y su actividad ya no hace activo al padre. Funciona aunque la carpeta ya no exista.
- `[workspace] temporary_containers = ["<ruta>"]` — las hijas directas se muestran en su propia sección "Temporal", visible y colapsada, conservando su estado e historia.

**Un cliente con varios dueños, registro compartido, repos confidenciales (#95)** — todas las claves son opcionales y vacías por defecto:

- `[workspace] client_owner_aliases = { "acme-labs" = "acme" }` — asigna un dueño entero (una organización o una cuenta personal) a un cliente. Todo repo de ese dueño, incluso uno creado mañana, cae en el cliente sin override por proyecto. La escalera de atribución, gana la primera coincidencia: **`client_overrides` (por proyecto) > `client_owner_aliases` (por dueño) > `personal_orgs` / `client_orgs` > el resto** (externos / referencia, carpeta compartida). El alias también aplica a una carpeta padre sin git (`_acme-labs`) y suma para el cliente en la mayoría de repos hijos. Un alias gana sobre `personal_orgs`, así una cuenta que es "tuya" en una máquina puede agruparse bajo un cliente.
- `[workspace] client_registry = "~/shared/clients.toml"` — registro de clientes opcional y **de sólo lectura** que varias máquinas comparten para agrupar igual (una ruta relativa es relativa a `~/.moolmesh`). Se fusiona debajo de los valores locales: la config local gana en una clave en conflicto, las listas se unen y nunca se copia a `config.toml`. Si falta o es inválido se avisa una vez en el log y se sigue con la config local. Formato (todas las claves opcionales; `personal_orgs` es por máquina a propósito y no se lee de ahí):

  ```toml
  version = 1
  client_orgs = ["acme", "globex"]
  exclude_owners = ["initech"]
  exclude_repos = ["globex/secret-plans"]

  [client_owner_aliases]
  "acme-labs" = "acme"

  [client_overrides]
  "git_remote:github.com/globex/widget-services" = "acme"
  ```

- `[workspace] exclude_owners = ["initech"]`, `exclude_repos = ["globex/secret-plans"]` — repos confidenciales que **nunca se leen**: ni `git fetch`/`git log`, ni llamadas a la API de GitHub (issues, PRs, milestones, projects, chequeo de identidad); `repo add` (ruta, `--board`, `--remote`, `--owner`) los rechaza (`--owner` sobre un dueño excluido se rechaza antes de listar nada), `repo sync`/`backfill-pr-stats` los saltean, y desaparecen del portfolio, de las herramientas MCP (`get_portfolio`, `get_portfolio_grouped`, `get_portfolio_production`, `get_board_issues`, `get_snapshot`, `get_github_projects`, `get_github_references`, `get_github_issue_events`, `get_activity`) y de `/api/repos`. La comparación ignora mayúsculas; `exclude_repos` acepta `owner/repo`, `github.com/owner/repo` o una URL de GitHub. Un repo registrado **antes** de excluirlo conserva sus datos guardados — el daemon sólo lo saltea (se loguea una vez por repo). Para borrarlos: `mool repo remove <ruta | owner/repo>` (entrada de config y sus filas de `github.db`). Registrar un clon local por ruta igual lee una vez su URL de `origin` para saber el dueño, y ahí se detiene.

**Desglose por persona, opt-in (#83)** — el outcome del portfolio no distingue personas por defecto. Un coordinador de equipo puede encender un desglose por login de GitHub, leído sólo de lo que `github.db` ya tiene cacheado (ninguna llamada nueva a GitHub):

```toml
[team]
per_contributor = true                                  # default false
contributor_aliases = { "alice-acme-old" = "alice-acme" } # opcional; varios logins → un alias se suman
bot_logins = ["ci-runner-acme"]                         # opcional; se suma a dependabot, *[bot], app/*
```

Encendido, `get_portfolio_production` (MCP) y `/api/workspace/portfolio/production` traen `per_contributor: true` y, por proyecto, `contributors` (`{login o alias: PRs mergeadas, issues cerradas / abiertas, totales y en la ventana, y líneas +/- de PR cuando sus stats están cacheadas}`) y `contributors_bots`; los digests diario y semanal suman un bloque "Por persona"; la tarjeta de producción del dashboard muestra "vista por persona activa" y el desglose en el tooltip de cada proyecto. Una PR mergeada se acredita a su autor, una issue a su primer assignee que no sea bot (si no, a su autor); cada ítem a una sola persona, así que la suma por persona es el total menos los bots. Los bots — y los ítems sin login — cuentan en los totales, nunca como persona. Con la opción apagada (o ausente) toda salida es byte por byte la de antes. Los digests ya cacheados conservan su texto hasta regenerarse.

**Historia completa una vez:** `mool repo sync --all-registered [--all | --days N]` sincroniza todos los repos registrados en una pasada acotada y reanudable (el error de un repo nunca frena al resto) e imprime un resumen. Con `--all` ingesta la historia git completa **y** la historia completa de issues/PRs (el poll incremental tiene un tope de 1000 ítems por repo), y marca cada repo `history_complete`; hasta entonces el portafolio rotula los totales de outcome `desde <primer commit ingestado>` en lugar de "all-time". Los repos registrados que nunca se encendieron localmente se pliegan en un subgrupo colapsado "registrados sin actividad" por cliente, y un remote de GitHub que nunca se registró dice "no medido" (distinto de "— sin repo" y de un "0 entregado" medido).

---

## Observador de tmux

Una vista **Tmux** (`/tmux`) y el comando `mool tmux` observan las sesiones tmux de esta máquina y de hosts remotos por SSH. Todo es **de sólo lectura** — sólo `list-panes` y `capture-pane`, nunca una escritura a un pane — y los hosts remotos se leen con `BatchMode`, en un solo comando `ssh` por host y barrido. El observador está documentado en [`docs/TMUX.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.es.md) (English: [`docs/TMUX.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.md)).

La vista muestra máquina → sesión → ventana → pane, con:

- un **estado de dos ejes por pane** — **actividad** (`trabajando` / `quieto` / `muerto`) y **atención** (`te_necesita` / `para_revisar` / `nada`) se combinan en el color (rojo cuando te necesita: permiso, `(y/n)`, una pregunta para el usuario — `te necesita: te hizo una pregunta` —, error al final, proceso muerto o trabado; verde cuando trabaja; ámbar cuando terminó y espera revisión; gris si no), con histéresis para que un barrido ruidoso no haga parpadear. La **regla A** decide si un turno terminado pasa a ámbar: sólo si la última indicación fue tuya (se vio "tú escribiendo" en ese pane antes de enviarla); una indicación automática lo deja gris, y un origen desconocido cuenta como tuyo (conservador). Un `para_revisar` ámbar **vence a la 1 h** (`review_expires_minutes`). La opción de usuario de tmux `@mool-role` (`supervisado` pide revisión siempre, `silencioso` nunca, `auto` sigue la regla A) se lee sólo del pane, ventana o sesión y nunca se infiere. Cada ventana muestra su punto de actividad, distintivos `🔴 n` / `🟡 n`, una tira de puntos en orden de pane y borde rojo sólo si algo te necesita; **visto** despeja el ámbar al instante (automático por actividad de clientes adjuntos o al escribir, al abrir el popover del pane, con el botón **marcar visto** / `POST /api/tmux/seen`). Las ventanas se pueden silenciar con 🔕 (`POST /api/tmux/mute`): quedan colapsadas, fuera del panel en vivo y nunca se mandan al LLM;
- **categorías de pane** — `agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh` u `otro`, deducidas de su comando, los nombres de sus procesos hijos (sólo nombres base, nunca se guardan) y su título, y corregibles por el LLM hasta que cambie el comando o los procesos. Cada categoría tiene su forma: el agente es una tarjeta completa (proveedor, frase destacada, detalle concreto, ubicación y enlace a la sesión), monitores y servidores son líneas únicas, el shell ejecutando es mediano, el shell inactivo es una fila mínima `tmux_id · shell · ubicación`, y editor/ssh/otro son compactos;
- una **frase corta en español por pane** (con su pista y tope de caracteres por categoría) y un resumen por ventana, generados por servidores LLM OpenAI-compatibles configurables con failover, `timeout`, `max_concurrent` y `local` por servidor, y sólo para panes cuyo contenido cambió; los shells inactivos reciben una frase programática `shell · <ubicación>` y los panes privados una frase sólo con metadatos, sin pedir al LLM. Un servidor es local cuando `local = true` o su URL apunta a localhost/una red privada; todo lo demás es **nube**, y es **opt-in**: un servidor en la nube recibe contenido redactado de los panes **fuera de esta máquina**, contradiciendo el zero-cloud por defecto de MoolMesh — el servicio registra un aviso explícito al arrancar y el estado de la API lo marca `cloud: true`. Sin servidores la vista funciona con frases programáticas. Las claves se leen al ejecutar desde `key_env` (variable de entorno), o `key_file` + `key_var`; nunca se escriben en el config;
- **todos los proveedores de agente mapeados** a su sesión de MoolMesh: Claude es `exacto` por su propio registro; el resto se mapea como `probable` por proveedor, carpeta/árbol del proyecto y actividad reciente, con el tiempo para desempatar, y queda sin mapear si sigue ambiguo. Cada agente mapeado lleva su `confidence` y la antigüedad de su último evento;
- las **señales programáticas** — comando, estado, "cambió hace X" desde la huella normalizada de la pantalla (se ignoran spinners, relojes, contadores y duraciones), proyecto, categoría, ubicación, la sesión de agente mapeada con su enlace — y la antigüedad de cada frase; un clic en un pane abre su **cola redactada** (y su detalle cuando existe) y, en panes `para_revisar`, la acción **marcar visto**. La detección de agentes y los patrones de permiso/trabajo/error salen de un **registro TOML**: los defaults vienen dentro del paquete y un archivo opcional del usuario `~/.moolmesh/tmux-patterns.toml` se fusiona encima (una lista reemplaza a la default; una clave `*_extra` se suma; TOML o regex inválidos avisan con un warning y caen a los defaults). Un agente se detecta por nombre de comando o por argumentos de un proceso hijo (por ejemplo `node …/codex`), incluido `agy`/`antigravity`, así se agregan agentes y textos de prompt sin tocar código;
- un **panel en vivo** fijo a la derecha con etiquetas de color determinísticas por proyecto (FNV-1a → 12 tonos que evitan los colores del semáforo), **“Ahora”** (panes activos, panes que cambiaron en los últimos 60 s y panes donde **estás escribiendo** — `tú escribiendo` —; primeras 6 palabras de la frase) y **“Actividad”** (las últimas **24 h**, configurable con `feed_hours`, mezclando transiciones de dos ejes con eventos de frase, `escribiendo` e **📨 indicación** — `recibió indicación (tuya|automática): …`; las más nuevas primero), alimentados cada 5 s por `/api/tmux/activity`. El panel es **redimensionable** (arrastrá el borde izquierdo, doble clic reinicia) y colapsable; un clic en una entrada abre los acordeones del pane, hace scroll hasta él y lo resalta. Los filtros viven en `localStorage` y se aplican **en el servidor** (`hide_cats`, `hide_labels`, `only_label`, `hide_hosts`, `only_host`, `attention`, `kinds`): chips de categoría (monitor de flujo y monitor del sistema apagados por defecto), chips de máquina (clic oculta o muestra, Alt+clic o doble clic deja sólo esa máquina, **mostrar todas** reinicia), chips de proyecto agrupados por máquina con la abreviatura de 4 caracteres de la máquina antes de cada grupo y las etiquetas mandadas como `host/label` (clic oculta, Alt/doble clic deja sólo ese, **mostrar todos** reinicia), el interruptor **aplicar también a la vista principal** (apagado por defecto; aplica sólo el filtro de máquina a la vista principal), **solo lo que te necesita o está para revisar** y el chip de indicaciones. Cada entrada muestra la abreviatura de 4 caracteres de la máquina antes del proyecto. Los contadores de arriba son **te necesitan / para revisar / trabajando / quietos**, y el título de la pestaña cuenta `(n) Terminales` con favicon de canvas (rojo / ámbar / gris);
- **controles de vista, teclado y enlaces** — una fila debajo de la barra elige la **vista** (`por máquina`, la de siempre, o el tablero de **atención**: Te necesita / Para revisar / Trabajando / Quietos, con lo más viejo arriba), las **columnas** (`auto` o de 1 a 5; `auto`/1/2 en pantallas angostas) y la **densidad** (`cómoda`, la de siempre, `compacta` con una línea por pane y los quietos plegados, o `mínima` con solo la tira de puntos); las tres se guardan por navegador en `localStorage`. Una **búsqueda** local (`/`) filtra panes y los atajos permiten moverse: `n`/`p` rojo siguiente/anterior, `a` ámbar siguiente, `0`–`9` máquina, `f` solo atención, `v` visto, `Enter` popover, `?` ayuda. `/tmux#pane=<clave>` abre directamente el popover de un pane. Los panes rojos, ámbar y trabajando muestran su **tiempo en el estado** (`rojo hace 12 min`); el panel en vivo pliega sus filtros (`▸ Filtros (n activos)`), suma un chip **frases**, agrupa transiciones repetidas y pasa a cajón por debajo de 1024 px. No hay notificaciones del navegador;
- **orden personalizado de pestañas** — arrastrá el asa ⠿ de una tarjeta (o usá teclado/botones) para reordenar ventanas dentro de una sesión; el orden se guarda en el servidor con `POST /api/tmux/order` (`tmux_order`), así es el mismo en todos los navegadores. Es sólo visual: la numeración de tmux, el orden de los panes dentro de una tarjeta y el panel en vivo no cambian;
- una **API para agentes** — `GET /api/tmux` acepta `?light=rojo|ambar|verde|gris`, `?attention=1` (rojo y ámbar, como `only_attention` de la herramienta MCP) y `?host=<nombre>`, combinados con AND: se podan las ventanas, sesiones y hosts vacíos, `counts` mantiene los totales globales y un campo `filter` repite lo pedido. Un valor incorrecto o un parámetro o host desconocido responde `400` con `{"error", "param", "accepted"}`. `GET /api/tmux/schema` sirve un JSON Schema del documento (descripción de cada campo y los enums de `state`, `attention`, `light`, `category` y `activity`), enlazado desde el documento como `schema_url`; `version` sigue en `1`. Sin parámetros, el documento no cambia salvo por `schema_url`;
- la **herramienta MCP `get_tmux_overview`**, que lee la misma foto desde `tmux.db` en sólo lectura (nunca recolecta tmux, llama al LLM ni incluye texto de pantalla).

**Privacidad.** Antes de mandar nada al LLM se redactan secretos: tokens (`sk-`, `ghp_`, `github_pat_`, `xox?-`, `AKIA`), `Bearer`, JWT, claves privadas, líneas `KEY=` / `TOKEN=` / `SECRET=` / `PASSWORD=` y cadenas largas hex/base64. Un pane cuyo directorio coincide con la lista de privacidad activa no manda contenido y muestra "oculto por privacidad". `[tmux] privacy` elige esa lista para la vista `/tmux`: `shared` (por defecto) oculta la `denylist_file` compartida, `own` usa `privacy_terms` más `privacy_file` (`~/.moolmesh/tmux-privacy-denylist.txt`), y `off` no oculta nada; la lista elegida decide tanto lo que oculta la vista como lo que `/tmux` manda al LLM (la pantalla del pane y los mensajes de sesión de `events.db`, igual redactados), y un LLM de nube registra un aviso cuando el modo no es `shared`. `[tmux] privacy_match` mantiene la comparación `substring` por defecto o elige `segment` (el término tiene que ser igual a un segmento ENTERO de la ruta separado por `/`; el valor configurado se recorta y pasa a minúsculas); `mool tmux privacy-check [--json]` informa el modo activo y a cuántos panes oculta cada término, sin imprimir rutas ni nombres. Sólo el MCP `get_tmux_overview` (y el resto de MoolMesh) aplica siempre la denylist compartida. `[workspace] hide_project_names` (por defecto `false`) enmascara los nombres de proyecto y ventana en la superficie visible (API, vista, panel en vivo y eventos) y sirve claves de ventana con hash (`host:session:#<sha1(name)[:10]>`), resolviéndolas al escribir. La API key nunca va al config: se lee al ejecutar de `key_env`, o de un archivo (`key_file`) y una variable (`key_var`).

**Estado.** Un SQLite nuevo y separado — `~/.moolmesh/tmux.db` — guarda la foto actual, el historial con retención, `tmux_seen` (marcas de visto, se podan a los 2 días), `tmux_muted` (ventanas silenciadas), `tmux_order` (orden personalizado de pestañas por sesión), `tmux_feed` (frase ya redactada, `tú escribiendo` y eventos 📨 indicación — nunca el texto escrito ni la pantalla) y `tmux_review` (finalizaciones `para_revisar` pendientes, restauradas entre reinicios mientras sigan frescas). `POST /api/tmux/seen`, `POST /api/tmux/mute` y `POST /api/tmux/order` son sólo JSON, `application/json`, con verificación de mismo origen, y sólo escriben ese estado en `tmux.db`; nunca tocan tmux, `events.db`, `workspace.db`, `github.db` ni datos de proveedores. El observador no toca `events.db`, `workspace.db` ni `github.db`, y el texto de las pantallas nunca se guarda.

**Apagado por defecto.** `[tmux] enabled = true` en `config.toml` enciende el observador dentro del daemon/dashboard; se acompaña de endpoints OpenAI-compatibles configurables en `[[tmux.llm_servers]]` (`name`, `url`, `model`, `key_env`, `key_file`, `key_var`, opcionales `timeout`, `max_concurrent`, `local`). Los comandos:

```bash
mool tmux status [--json]              # una línea por pane, o el documento JSON de /api/tmux
mool tmux privacy-check [--json]       # conteo de panes ocultos por término, sin rutas ni nombres
mool tmux serve [--host H] [--port P]  # servidor sólo-tmux: /tmux, /api/tmux, /api/tmux/schema, /api/tmux/activity, /api/tmux/pane, /health, POST /api/tmux/seen, /api/tmux/mute, /api/tmux/order
mool tmux demo [--stop]                # sesión falsa y desechable mool-demo; --stop la borra
```

`mool tmux serve` corre sin los watchers del daemon, así se puede probar la vista junto a un daemon ya corriendo. El servidor sólo-tmux escucha en localhost (`127.0.0.1`) por defecto; exponelo con `--host 0.0.0.0` solo en redes de confianza (por ejemplo una tailnet). `mool tmux demo` crea una sesión tmux local desechable llamada `mool-demo` con scripts falsos (spinner trabajando, pedido de permiso, agente terminado, error de shell, monitor del sistema, servidor con log y shell inactiva — sin agentes reales, red ni LLM) para probar `/tmux`, capturas y onboarding; no reproduce la estación de nadie, y `--stop` la borra.

Toda la config es opcional:

```toml
[tmux]
enabled = true
hosts = ["ssh-host"]             # alias de ~/.ssh/config
local_interval = 5               # segundos entre barridos locales
remote_interval = 15             # segundos entre barridos de cada host remoto
capture_lines = 300              # capture-pane -J -S -300
max_chars = 6000                 # tope de caracteres que van al LLM por pane (la cola)
agent_max_chars = 3000           # últimos mensajes de la sesión del agente, si el pane está mapeado
max_per_server = 2
history_days = 7
feed_hours = 24                  # ventana de historial del panel en vivo
review_expires_minutes = 60      # el ámbar de la regla A vence a la 1 h
denylist_file = "~/.moolmesh/privacy-denylist.txt"
privacy_match = "substring"      # o "segment": segmento ENTERO de la ruta separado por /
dashboard_url = ""               # base del enlace a la sesión del agente
ssh_options = []
muted = []                       # claves host:sesión:ventana ocultas al LLM y al panel en vivo

# LLM local (Ollama; sin clave)
[[tmux.llm_servers]]
name = "ollama"
url = "http://localhost:11434/v1"
model = "qwen2.5:14b"
# timeout = 30
# max_concurrent = 2

# LLM en la nube (opt-in): recibe contenido redactado de los panes fuera de esta máquina.
[[tmux.llm_servers]]
name = "openrouter"
url = "https://openrouter.ai/api/v1"
model = "openai/gpt-4o-mini"
key_env = "OPENROUTER_API_KEY"
timeout = 60
max_concurrent = 4
```

`hide_project_names` vive en la sección `[workspace]` de `config.toml`. El archivo de patrones `~/.moolmesh/tmux-patterns.toml` es opcional; las reglas de fusión, los patrones por agente y cada campo están en [`docs/TMUX.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.es.md).

---

## Configuración y seguridad

MoolMesh lee sesiones de agentes y sólo escribe su propio estado en `~/.moolmesh/`; no hay cuentas, ni nube, ni autenticación. El dashboard y el servidor autónomo de tmux escuchan en `localhost` por defecto; para acceso remoto usá un proxy inverso del mismo origen o una red privada (por ejemplo una tailnet), nunca los expongas tal cual.

**Chequeo de `Host` (`421`).** Cada pedido al dashboard (HTML, JSON, SSE y `POST`) y a `mool tmux serve` revisa la cabecera `Host` (se ignora el puerto, sin distinguir mayúsculas). Acepta `localhost`, `127.0.0.1`, `::1`, el host del bind cuando es explícito (no un comodín como `0.0.0.0`, `::` o `*`) y el nombre de esta máquina; cualquier otro nombre recibe `421` con `{"ok": false, "error": "Host no permitido"}` (un aviso por host rechazado en el log). Los nombres que no son locales — un nombre de tailnet / MagicDNS, una IP de LAN o el host de un proxy inverso — van en la nueva `[dashboard] allowed_hosts` de `~/.moolmesh/config.toml` (compartida por el dashboard y `mool tmux serve`):

```toml
[dashboard]
allowed_hosts = ["devbox.example.ts.net", "100.64.0.10"]
```

**Sin CORS.** Las respuestas ya no llevan `Access-Control-Allow-Origin` (ni JSON, ni SSE, ni escrituras): las páginas se usan desde su propio origen. Una página servida desde otro origen ya no puede leer la API; si hace falta, ponela bajo el mismo origen con un proxy.

**Escrituras.** Los endpoints de escritura de tmux (`/api/tmux/seen`, `/api/tmux/mute`, `/api/tmux/order`) y `/api/generate-reports` exigen `POST`, `Content-Type: application/json`, `Origin` del mismo origen cuando viene y un cuerpo con un objeto JSON; `/api/generate-reports` antes era `GET` y ahora responde `405` (`Allow: POST`) a `GET`.

**Diagnóstico.** `mool doctor` sale con `1` cuando falla un chequeo (`N passed, M failed`); los avisos (sin token de GitHub, daemon apagado, servidores MCP viejos) no cuentan y mantienen el código `0`. Su chequeo de puerto usa el endpoint registrado del daemon en ejecución e informa una discrepancia cuando `/health` responde por un PID distinto del pidfile.

---

## Servidor MCP (API inter-agentes)

MoolMesh expone un servidor MCP de solo lectura vía stdio, permitiendo que cualquier agente compatible con MCP consulte los datos de sesión.

El servidor MCP usa [PEP 723](https://peps.python.org/pep-0723/) (inline script metadata) para sus dependencias (el paquete `mcp`). Esto mantiene MoolMesh con cero dependencias externas mientras permite que el servidor MCP funcione de forma independiente.

### Configuración rápida

```bash
mool mcp setup                  # Claude Code (global, scope usuario)
mool mcp setup claude-desktop   # Claude Desktop (macOS/Linux/Windows)
mool mcp setup cursor           # Cursor IDE
mool mcp setup codex            # Codex (OpenAI CLI)
mool mcp setup qwen             # Qwen CLI
mool mcp setup opencode         # OpenCode
mool mcp setup antigravity      # Antigravity (~/.gemini/config/mcp_config.json)
mool mcp setup json             # Imprimir JSON para cualquier cliente MCP
```

El comando auto-detecta el método de instalación (pipx / uv tool / pip / venv), encuentra las rutas correctas de Python y del servidor, y verifica la dependencia `mcp`. Si `mcp` no está instalado, muestra el comando exacto, o usa `--install-deps` para instalarlo automáticamente:

```bash
mool mcp setup --install-deps
```

`--install-deps` instala `mcp>=1.2.0,<2` (la cota importa: `mcp` 2.x es incompatible) de la forma que requiere tu método de instalación:

| Instalado con | `--install-deps` ejecuta |
|---------------|--------------------------|
| `pipx install moolmesh` | `pipx inject moolmesh "mcp>=1.2.0,<2"` |
| `uv tool install moolmesh` | `uv pip install --python <python del tool> "mcp>=1.2.0,<2"` |
| `pip install moolmesh` (venv o sistema) | `<python> -m pip install "mcp>=1.2.0,<2"` |

Los entornos de `uv tool` no traen pip, así que `python -m pip` no funciona en ellos. Si `uv` no está en tu `PATH`, reinstala incluyendo la dependencia: `uv tool install --with "mcp>=1.2.0,<2" moolmesh --force`.

Usa `--dry-run` para previsualizar sin cambiar nada: con Claude Code imprime los comandos `claude mcp remove` / `claude mcp add` que ejecutaría (nunca los ejecuta), y con los otros clientes la configuración que escribiría.

### Configuración manual

Si preferís configurar manualmente, apuntá el cliente al intérprete Python del
entorno donde está instalado MoolMesh (y `mcp`), y ejecutá el servidor como módulo
(requiere `mcp>=1.2.0,<2` en ese entorno, p. ej. `pipx inject moolmesh "mcp>=1.2.0,<2"`
o `uv pip install --python /ruta/a/python "mcp>=1.2.0,<2"`):

```json
{
  "mcpServers": {
    "moolmesh": {
      "command": "/ruta/a/pipx/venvs/moolmesh/bin/python",
      "args": ["-m", "hub.mcp_server"]
    }
  }
}
```

En Windows el intérprete es `...\Scripts\python.exe`. No uses
`uv run /ruta/a/hub/mcp_server.py`: ejecuta el script en un entorno aislado sin el
paquete `hub` y falla con `No module named 'hub'`.

### Herramientas disponibles

Todas las herramientas son de sólo lectura.

| Herramienta | Descripción |
|-------------|-------------|
| `get_server_info` | Versión en ejecución vs instalada de este servidor MCP, más un bloque `freshness` — llamala si los resultados parecen inconsistentes: un servidor desactualizado hay que reiniciarlo |
| **Eventos y sesiones** | |
| `get_recent_events` | Últimos N eventos de todos los proveedores (`offset` para paginar) |
| `get_active_sessions` | Sesiones activas en las últimas N horas (tiempo transcurrido real: UTC `now` menos N horas, independiente del formato de texto del timestamp) |
| `get_sessions` | Sesiones con metadata (título, modelo, branch, cwd), filtrables por proveedor y branch (misma ventana real de horas) |
| `get_session_detail` | Metadata, estadísticas y `linked_sessions` de una sesión |
| `get_session_events` | Eventos de una sesión, paginados (hasta 500 por página), con `text_mode` none / snippet / full; las sesiones de Pi muestran sólo la rama activa |
| `get_token_usage` | Consumo de tokens por proveedor |
| `get_tool_stats` | Herramientas más usadas por los agentes de IA |
| `search_events` | Búsqueda de texto completo en resúmenes de eventos (más nuevos primero) |
| `search_session_content` | Búsqueda de texto completo en el texto completo guardado de los eventos |
| `get_project_activity` | Resumen completo del proyecto con estadísticas |
| **Correlación** | |
| `get_branch_sessions` | Sesiones correlacionadas con un branch de git |
| `get_session_chain` | Sesiones vinculadas a una sesión (predecesoras y sucesoras) |
| **Workspace y portafolio** | |
| `list_workspaces` | Workspaces conocidos con conteos de sesiones, archivos y toques de filesystem |
| `get_session_workspaces` | Workspaces que tocó una sesión |
| `get_workspace_sessions` | Sesiones que tocaron un workspace |
| `get_workspace_touches` | Toques de filesystem atribuidos a un workspace |
| `get_workspace_activity` | Actividad por día de un workspace (sesión / filesystem / git) |
| `get_portfolio` | Rollup del portafolio de toda la máquina (con `sessions_worked` / `days_worked`) |
| `get_portfolio_grouped` | El portafolio agrupado por cliente → proyecto → materiales, con `freshness` |
| `get_portfolio_production` | Tira de producción por proyecto: días trabajados, outcome (histórico y en la ventana), desglose por persona opcional, `freshness`; los repos seguidos de GitHub sin sesiones locales aparecen con `sessions_measurable: false` (cambio 9) |
| `get_delivery_candidates` | Trabajo probablemente entregado, como candidatos con confianza |
| **GitHub** | |
| `get_board_issues` | Issues de un repo por label, assignee y antigüedad, con conteos de abiertas/cerradas por día local |
| `get_snapshot` | El snapshot versionado de `mool snapshot export` ([`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md)) |
| `get_github_projects` | Tableros Projects v2 y los campos tipados de cada tarjeta (`github_projects`, `github_project_item_fields`) más `content_repo`, filtrables por repo/tablero y paginados |
| `get_github_references` | Referencias extraídas (`github_references`) con filtros por repo fuente y destino y paginación |
| `get_github_issue_events` | Historial de estados (`github_issue_events`) por repo, issue y rango de días locales, paginado (`occurred_at` en UTC, `project_id` y `source`) |
| `get_activity` | El documento `activity.v1`, la misma salida que `mool activity export` con los mismos filtros (`since`, `until`, `repo`, `allow_incomplete`, `reference_sources`) |
| **Tmux** | |
| `get_tmux_overview` | Última foto del observador de tmux desde `tmux.db` (luces, categorías, frases y resúmenes por host/sesión/ventana/pane, confianza del agente mapeado; `only_attention` deja rojo/ámbar); nunca recolecta tmux, llama a un LLM ni incluye texto de pantalla |

Recursos: `hub://schema` (esquema de base de datos), `hub://projects` (lista de proyectos con estadísticas).

El servidor abre SQLite en modo solo lectura (`?mode=ro`). Se ejecuta como un proceso separado (~15-20 MB RAM), independiente del dashboard.

Un servidor más viejo que la versión instalada lo dice: `get_server_info` devuelve
`stale: true`, las herramientas que devuelven un objeto agregan la clave `stale_server`
y la primera detección queda registrada una vez en el log. Además cada servidor se
anota en `~/.moolmesh/run/mcp-<pid>.json` (se borra al salir) para que `mool doctor`
liste los que corren código viejo — es estado propio de MoolMesh, no datos de proveedores.

---

## Resúmenes narrativos (Digests)

Code Timeline genera resúmenes diarios y semanales para cada repositorio registrado. Abre en el resumen de ayer (el último día completo); el botón `Hoy ↻` cambia la fecha y carga hoy.

| Nivel | Qué contiene | Cuándo |
|-------|-------------|--------|
| **L1** | Estadísticas SQL crudas (commits, PRs, issues, LOC) | Siempre disponible |
| **L2** | Plantilla estructurada con puntos clave | Siempre disponible |
| **L3** | Párrafo narrativo generado por LLM | Cuando hay un proveedor LLM configurado |

L3 funciona con cualquier API compatible con OpenAI. Configura un endpoint único en `~/.moolmesh/config.toml`:

```toml
[llm]
provider = "openrouter"
api_url  = "https://openrouter.ai/api/v1"
model    = "google/gemma-4-31b-it:free"
api_key  = "sk-or-v1-..."
```

Para un proveedor local ordenado, usa `provider = "qwen_local"` con entradas `[[llm.servers]]`. Los servidores se prueban en el orden escrito:

```toml
[llm]
provider = "qwen_local"

[[llm.servers]]
name           = "primary"
url            = "https://llm-a.example.ts.net/v1"
model          = "model-a"
key_file       = "~/.config/llm/keys.env"
key_var        = "MODEL_A_KEY"
timeout        = 120
max_concurrent = 3
local          = true

[[llm.servers]]
name           = "backup"
url            = "https://llm-b.example.ts.net/v1"
model          = "model-b"
key_env        = "MODEL_B_KEY"
timeout        = 120
max_concurrent = 3
local          = true
```

Cada servidor acepta `name`, `url`, `model`, `key_file`, `key_var`, `key_env`, y opcionales `timeout` (segundos, 120 por defecto), `max_concurrent` (3 por defecto) y `local` (booleano). La clave se lee al momento del pedido desde `key_env` o `key_file`/`key_var`; nunca escribas la clave en `config.toml`. Un `~` en `key_file` se expande con el `HOME` del proceso que corre MoolMesh: si lo corrés con otro `HOME` (una copia de prueba, un usuario de servicio), usá una ruta absoluta; si no, la clave no se encuentra y el servidor responde 401. `qwen_local` solo acepta URLs de servidores locales (`localhost`, redes privadas o una tailnet); una URL no local se rechaza con un error claro aunque tenga `local = true`. El failover al siguiente servidor ocurre solo ante error de red/000, HTTP 502, HTTP 503 o timeout del servidor; cualquier otra respuesta (400/401/500, JSON inválido) falla la operación sin probar otro servidor. Si fallan todos los servidores, el pedido falla sin caer a otro proveedor y el resumen usa L2. Como máximo hay `max_concurrent` pedidos en vuelo por servidor (3 por defecto). El cliente local manda `stream = false`, temperatura baja y `chat_template_kwargs = {"enable_thinking": false}` (`thinking_kwargs = false` en un servidor lo suprime). Un servidor también puede fijar `headers = { "X-Nombre" = "valor" }` con cabeceras fijas que no sean secretos (los nombres con pinta de credencial se descartan con un aviso); `session_header` es sólo de tmux (ver `docs/TMUX.es.md`).

**Contenido y privacidad del prompt.** Los prompts L3 están en español, prohíben inventar en forma explícita y no especulan (solo hechos de los datos del prompt, sin causas, motivos ni intenciones, y sin expresiones como `probablemente`, `sugiere`, `posiblemente`, `parece` o `podría deberse`), y nombran los PRs e issues reales con número y título. El prompt semanal recibe un contexto corto de la semana anterior (su L3 cacheado si existe; si no, sus cifras L2) y pide qué siguió y qué cambió sin inventar; no se piden datos ausentes como velocidad de review ni tendencias contra semanas anteriores sin datos. Con `[workspace] hide_project_names = true`, todos los prompts (con cualquier proveedor) enmascaran el repo con `masked_label` y enmascaran las apariciones de owner/repo en branches, paths, títulos, autores y el contexto de la semana anterior. La comparación ignora mayúsculas; los límites de token tratan `/`, `-`, `_` y la puntuación como separadores y las letras/dígitos Unicode como caracteres de token. Limitación conocida: las concatenaciones camelCase sin separador (como `acmeWidget` o `WidgetHelper`) y los nombres con una letra o un dígito pegados (como `widget2`) no se enmascaran. Con el flag apagado, los nombres reales van solo a `qwen_local` (validado como servidor local); cualquier otro proveedor (`ollama` o un endpoint OpenAI-compatible externo) recibe el mismo prompt enmascarado que con `hide_project_names` activo. Si un L3 falla, con `force=1` se conserva el L3 previo si existía; si no había L3, el digest queda en L2.

Proveedores soportados: OpenRouter, OpenAI, Together, Groq, Ollama y `qwen_local`. Si el LLM no está disponible, los resúmenes caen automáticamente a L2.

### Backfill de digests

Genera narrativas L3 faltantes para días locales pasados (hasta ayer) con el proveedor local `qwen_local`:

```bash
mool digest backfill --since 60d              # diario, desde ayer hacia atrás
mool digest backfill --since 8w --period weekly
mool digest backfill --since 60d --repo ownerhandle/acme --dry-run
mool digest backfill --since 2026-01-01 --max-concurrent 1
```

`--since` acepta `Nd`, `Nw` o `YYYY-MM-DD` y siempre termina ayer (día local); el backfill semanal cubre solo semanas completas de lunes a domingo. Los días o semanas sin actividad se saltean (`skip (sin actividad)`) y lo que ya tiene L3 también (`skip (L3 existente)`); las filas L2 existentes se intentan directamente sin servirse del caché L2. Cada L3 se escribe apenas se obtiene, así el comando es idempotente y reanudable tras un corte. `--dry-run` lista lo que haría y estima el tiempo sin llamar al LLM ni escribir. `--max-concurrent` limita los pedidos por servidor en esta corrida (1 por defecto). El comando exige `[llm] provider = "qwen_local"` y falla con un error claro si no está; nunca cambia de proveedor a mitad de corrida. El cliente del daemon permite hasta 3 pedidos por servidor: si el daemon está prendido, la suma total debe quedar en 3 o menos por servidor (bajá los límites o corré el backfill con el daemon parado).

### Export de digests

Exporta los digests **ya guardados** en `daily_digests` como Markdown y JSON — nunca llama al LLM ni genera digests:

```bash
mool digest export --since 30d --dir ./digests
mool digest export --since 2026-04-01 --until 2026-04-20 --period weekly --dir ./digests
mool digest export --since 30d --repo ownerhandle/acme --min-level 2 --dir ./digests
```

Cada digest se escribe en `DIR/<slug-del-repo>/<period>-<fecha>.md` y `.json` (esquema [`moolmesh.digest.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/digest.v1.schema.json), contrato en [`docs/DIGEST-EXPORT.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/DIGEST-EXPORT.es.md), inglés: [`docs/DIGEST-EXPORT.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/DIGEST-EXPORT.md)). `--since`/`--until` aceptan `Nd`, `Nw` o `YYYY-MM-DD` (fin por defecto: ayer; el semanal cubre semanas completas de lunes a domingo); para cada período se elige el nivel guardado más alto que cumpla `--min-level` (por defecto 3: L3 si existe; si no, L2, y así) y los períodos que sólo tienen niveles menores se informan como salteados por nivel. Con `hide_project_names` se enmascaran el repo, el slug del directorio y las apariciones de owner/repo dentro de la narrativa (branches, paths, títulos, autores) con `masked_label` / `mask_repo_text`, aunque el digest guardado se haya generado con nombres reales. Las escrituras son atómicas (`.tmp` + `fsync` + `os.replace`), idempotentes por hash de contenido (el contenido idéntico no reescribe los archivos ni toca su mtime; un L3 nuevo reemplaza un L2 exportado), los directorios nuevos quedan `0700` y los archivos `0600`, y no se escriben rutas absolutas ni datos del host. El informe final cuenta escritos, sin cambios y salteados por nivel.

---

## Reportes por lotes

Genera reportes de análisis en Markdown desde la línea de comandos:

```bash
# Reporte automático — escribe en ~/.moolmesh/reports/
mool report auto

# Contenido completo (sin truncar)
mool report auto --complete

# Filtrar por proyecto o proveedor
mool report --project myapp --provider claude --output ./exports
```

---

## Referencia del CLI

```
mool <comando> [opciones]

Comandos:
  dashboard              Iniciar el dashboard de monitoreo en vivo (primer plano)
  daemon start           Ejecutar el dashboard como servicio en background (--foreground: quedarse adelante)
  daemon stop            Detener el servicio en background (vuelve cuando el proceso terminó)
  daemon status          Mostrar PID, uptime, autoarranque, tamaño de log (exit 1 si un watcher está degradado)
  daemon restart         Reiniciar el servicio en background
  daemon install         Arrancar el daemon al iniciar sesión (launchd / systemd --user / Task Scheduler)
  daemon uninstall       Quitar el autoarranque creado por daemon install
  status [--json]        Atajo rápido para daemon status
  doctor                 Ejecutar diagnóstico del sistema (frescura, autoarranque, servidores MCP viejos; exit 1 si falla un chequeo)
  install                Instalar comando mool globalmente (~/.local/bin)
  discover [--json]      Listar todos los proyectos de agentes de IA descubiertos
  backfill               Importar historia de sesiones fuera de la ventana en vivo
  digest backfill        Generar digests L3 faltantes de días o semanas completas pasadas
  digest export          Exportar digests guardados a Markdown y JSON (sin llamadas al LLM)
  sessions               Listar sesiones con metadata (--hours, --provider, --branch, --json)
  export SESSION_ID      Exportar el transcript de una sesión (--format markdown|json, --output ARCHIVO)
  link ORIGEN DESTINO    Vincular dos sesiones relacionadas (--type continues|references|reviews)
  chain SESSION_ID       Mostrar las sesiones vinculadas a una sesión
  detect-links           Detectar vínculos temporales entre sesiones (--auto los guarda)
  report [auto]          Generar reportes de análisis en Markdown por lotes
  repo add [PATH]        Registrar un repositorio git (por defecto: directorio actual; --board, --remote, --owner)
  repo list              Listar repos registrados con conteo de commits
  repo remove [PATH]     Desregistrar un repositorio (por defecto: directorio actual; owner/repo si no hay clon)
  repo sync [PATH]       Re-ingestar historial de commits (--all, --all-registered)
  repo backfill-pr-stats Traer +/-, archivos e issues cerradas de PRs cacheadas
  repo backfill-issue-events Traer el historial de estados del timeline/GraphQL de issues y PRs cacheadas
  snapshot export        Snapshot JSON versionado de un repo para un rango de días
  activity export        Export JSON de actividad versionado: issues, PRs, tablero, enlaces, historial
  device init|show       Identidad de dispositivo opt-in para el export de esfuerzo
  effort export          Esfuerzo por dispositivo (repos listados, días locales) en JSON
  workspace ...          Eje Workspace: backfill, list, session, sessions, touches,
                         rollup, classify, portfolio, delivery, root add|list|remove
  tmux status [--json]   Una línea por pane, o el documento JSON de /api/tmux con --json
  tmux privacy-check [--json]
                         Conteo de panes ocultos por término, sin rutas ni nombres
  tmux serve [--host H] [--port P]
                         Servidor sólo-tmux: /tmux, /api/tmux, /api/tmux/schema, /api/tmux/activity, /api/tmux/pane, /health, POST /api/tmux/seen, /api/tmux/mute, /api/tmux/order
  tmux demo [--stop]     Crear o borrar una sesión tmux falsa y desechable
  mcp setup [TARGET]     Configurar servidor MCP (claude-code|claude-desktop|cursor|codex|qwen|opencode|antigravity|json)
  query events           Eventos recientes como JSON
  query sessions         Sesiones activas como JSON
  query tokens           Uso de tokens por proveedor como JSON
  query tools            Herramientas más usadas como JSON
  query search TEXTO     Buscar eventos por texto como JSON
  query project NOMBRE   Resumen de actividad de un proyecto como JSON
  query chain SESSION_ID Cadena de sesiones como JSON

Opciones globales:
  --version              Mostrar versión y salir

Opciones del dashboard / daemon:
  --port PORT            Puerto del servidor (por defecto: 5200)
  --host HOST            Host del servidor (por defecto: localhost)
  --project NAME         Filtrar por nombre de proyecto
  --providers LIST       Separados por coma: claude,codex,qwen,opencode,cursor,pi,antigravity
  --no-harvest           Servir pantallas y API sólo desde lo guardado (sin watchers ni harvesters)
  --log-level LEVEL      sólo dashboard: DEBUG|INFO|WARNING|ERROR (por defecto: INFO)

Opciones de backfill:
  --provider P           claude|codex|qwen|pi|antigravity|all (por defecto: todos los basados en archivos)
  --since AAAA-MM-DD     Sólo archivos modificados desde esta fecha local
  --dry-run              Contar lo que se procesaría; no escribe nada
  --limit N              Como mucho N archivos con datos nuevos por corrida (volver a correr continúa)
  --reparse codex|opencode  Re-ingestar con el parser actual (simula; --yes aplica, después de un respaldo)

Opciones de digest backfill:
  --since ND|NW|AAAA-MM-DD  Rango hasta ayer (día local); semanal: solo semanas completas
  --repo OWNER/REPO         Solo ese repo (owner/repo, nombre o ruta)
  --period daily|weekly     Período del digest (por defecto: daily)
  --dry-run                 Listar lo que se generaría y estimar el tiempo; sin LLM ni escrituras
  --max-concurrent N        Máximo de pedidos concurrentes por servidor en esta corrida (1 por defecto);
                            con el daemon prendido, la suma total debe quedar <= 3 por servidor
                            (bajá los límites o corré con el daemon parado)

Opciones de digest export:
  --since ND|NW|AAAA-MM-DD  Inicio del rango (día local); 60d, Nw o una fecha
  --until ND|NW|AAAA-MM-DD  Fin del rango (inclusive); por defecto: ayer
  --period daily|weekly     Período del digest (por defecto: daily); semanal: solo semanas completas
  --repo OWNER/REPO         Solo ese repo (owner/repo, nombre o ruta)
  --dir DIR                 Directorio de salida (DIR/<slug-del-repo>/<period>-<fecha>.md|json)
  --min-level N             Nivel mínimo de digest 1-3 (por defecto: 3); elige el nivel guardado más alto

Opciones de reportes:
  --complete             Modo contenido completo: sin truncar
  --daily                Sólo reportes por día (modo auto)
  --output DIR           Directorio de salida
  --provider PROVIDER    Filtrar por proveedor
```

Cada subcomando tiene su propio `--help`.

**Transcripts de sesión:** `mool export SESSION_ID` escribe Markdown (por
defecto) o JSON (`--format json`) a stdout o a `--output ARCHIVO`, con todos los
eventos de la sesión. Para las sesiones de Pi, que son árboles (`/tree` vuelve
atrás y ramifica), muestra sólo la rama en la que está el usuario; las ramas
abandonadas quedan en la base y en todas las demás vistas. Las sesiones de los
otros proveedores se muestran en el orden guardado.

### CLI para agentes (`mool query`)

Para agentes sin soporte MCP, `mool query` expone los mismos datos del servidor MCP via JSON en stdout:

```bash
# Últimos 10 eventos
mool query events -n 10

# Sesiones activas en las últimas 2 horas (tiempo real: UTC now - 2 h)
mool query sessions --hours 2

# Consumo de tokens por proveedor desde una fecha
mool query tokens --since 2026-06-01

# Herramientas más usadas en un proyecto
mool query tools --project moolmesh -n 5

# Buscar eventos que mencionen "daemon"
mool query search "daemon" --provider claude

# Resumen completo de actividad de un proyecto
mool query project moolmesh
```

Toda la salida es JSON válido — compatible con `jq`, parseable en cualquier lenguaje, o usable desde llamadas subprocess de agentes. También: `mool status --json` y `mool discover --json` para salida parseable por máquinas.

**Antes del primer arranque del daemon** todavía no existe `~/.moolmesh/events.db`. `mool query …` y `mool sessions --json` imprimen entonces un objeto JSON de error en stdout y salen con **1** (la misma salida `no_data` que `mool snapshot export` y `mool effort export`), sin crear la base:

```json
{"error": "no_data", "message": "...", "hint": "mool daemon start"}
```

Una base que existe pero no se puede leer responde igual con `"error": "db_unreadable"`. `mool sessions` sin `--json` muestra la sugerencia en stderr y sale con 1. (`mool status --json` mantiene la salida 0 con `"running": false`: "no corre" es un estado válido, mientras que una consulta sin datos no es una respuesta.) El SDK `mcp` es opcional: sin él `mool query` y `mool sessions` funcionan y no imprimen nada en stderr; sólo el arranque del servidor MCP avisa que falta.

### Endpoint de salud

Cuando el dashboard está corriendo, `GET /health` retorna:

```json
{"status": "healthy", "pid": 4242, "version": "1.36.1", "uptime_seconds": 3600, "events_count": 45231, "watchers": {"...": "..."}, "mode": "harvest"}
```

`status` es `degraded` cuando un watcher en ejecución está muerto o trabado.
`mode` es `harvest` normalmente y `no-harvest` cuando el daemon sirve sólo
datos guardados (`--no-harvest`, `MOOLMESH_NO_HARVEST=1` o
`[daemon] no_harvest = true`). `GET /api/freshness` devuelve el mismo bloque
`freshness` que las herramientas MCP.

---

## Arquitectura

```
hub/
  parsers/         Parsers JSONL + SQLite para cada proveedor
  adapters/        Normalizar entradas del proveedor → eventos unificados
  watchers/        Cosechadores de archivos: descubrir → offset → parsear → almacenar → SSE
  harvesters/      GitHarvester (120s) + GitHubHarvester (15s/60s)
  integrations/    GitHubClient (REST + GraphQL) + clientes LLM
  digests/         L1 Stats → L2 Plantilla → L3 Narrativa LLM
  correlation/     Enlaces AI ↔ Git: Co-Author, refs a issues, timestamps
  dashboard/       Servidor HTTP + SSE + 4 paginas HTML
  cache/           EventStore (events.db) + GitStore (github.db)
  mcp_server.py    Servidor MCP stdio (solo lectura, PEP 723 deps inline)
  cli.py           Punto de entrada del CLI
```

### Flujo de datos

1. **Discovery** escanea los directorios de cada proveedor buscando archivos de sesion
2. **Parsers** leen JSONL o consultan SQLite generando entradas tipadas
3. **Adapters** normalizan a `UnifiedEvent` con campos comunes
4. **Watchers** hacen polling incremental, almacenan atomicamente en SQLite y envian via SSE
5. **Dashboard** sirve el feed en vivo + analytics via HTTP + Server-Sent Events

Todo el estado se persiste en SQLite. Seguro ante crashes, semantica exactly-once via offsets transaccionales.

---

## Persistencia

| Base de datos | Ruta | Contenido |
|---------------|------|-----------|
| `events.db` | `~/.moolmesh/events.db` | Eventos de sesiones de IA, offsets de archivos, búfer de replay SSE |
| `github.db` | `~/.moolmesh/github.db` | Repos, commits, issues, PRs (y sus stats), campos de tableros, referencias, historial de estados de issues, milestones, resúmenes |
| `workspace.db` | `~/.moolmesh/workspace.db` | Atribución a workspaces, toques de filesystem, rollup del portafolio, días trabajados |

Las bases se crean automáticamente y migran al iniciar (migraciones versionadas;
una migración que reescribe filas respalda antes en `~/.moolmesh/backups/`, se
conservan las 5 más nuevas de cada tipo). Otros archivos en `~/.moolmesh/`:
`config.toml` (configuración), `daemon.log` (rota a `daemon.log.1` al pasar los
10 MB) y `hub.log` (CLI y servidores MCP), `run/` (el registro de servidores MCP
que lee `mool doctor`), `reports/` (`mool report auto`) y, sólo después de
`mool device init`, `device.json` (permisos 600).

---

## Confiabilidad

- **SSE sin brechas** — los campos `id:` habilitan reconexion del navegador con replay desde SQLite
- **Offsets transaccionales** — eventos y posiciones de archivo se actualizan en una sola transaccion
- **Seguridad ante crashes de Git** — excepciones capturadas por repositorio, timeout de 60s en `git fetch`
- **ETags de GitHub** — las respuestas 304 no consumen rate limit
- **Fallback de resúmenes** — LLM no disponible → plantilla L2, sin repos → estadísticas L1
- **Seguridad WAL de OpenCode** — SQLite solo lectura con timeout, nunca bloquea escrituras de OpenCode

---

## Relación con mool-ops

[mool-ops](https://github.com/fmicalizzi/mool-ops) es un paquete complementario aparte: un tracker de operaciones para un coordinador, con snapshots encadenados por repo, reportes por ronda y un resumen para la directiva, guardados en un repo privado de datos de cada organización. Vive en `fmicalizzi/mool-ops`, que es **privado hasta su primer release**, así que ese enlace da 404 si no te dieron acceso. Instalar MoolMesh no lo instala, y MoolMesh no depende de él.

mool-ops lee MoolMesh solo por dos exports versionados, llamados como subproceso, y nunca sus archivos SQLite. Ese contrato es:

| Export | Comando | Esquema | Desde |
|--------|---------|---------|-------|
| Snapshot | `mool snapshot export` | [`snapshot.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md) ([JSON Schema](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.schema.json)) | v1.31.0; la zona siempre tiene nombre desde v1.36.1 |
| Esfuerzo | `mool effort export` (después de `mool device init`) | [`effort.v1`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md) | v1.36.0 |

Un cambio en cualquiera de los dos esquemas sube primero su versión acá. El diseño que dio origen a mool-ops está en [`docs/proposals/mool-ops/`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/proposals/mool-ops/README.es.md) (#84).

---

## Hoja de ruta

MoolMesh empezó con sesiones de agentes de programación, pero la visión es **observar el trabajo, no sólo las sesiones** — atribuir cada toque de archivo al proyecto dueño, y llegar a ver una carpeta directamente, antes o sin un agente (VISION §6).

| Estado | Versión | Alcance |
|--------|---------|---------|
| **Entregado** | v1.6 | Vinculación entre sesiones, metadata de sesiones, export de texto completo, búsqueda full-text, correlación por branch de git |
| **Entregado** | v1.7 | **Proveedor Cursor (5.º)** — Claude, Codex, Qwen, OpenCode, Cursor; `mool mcp setup <cliente>` universal |
| **Entregado** | v1.8 | Daemon en Windows, cliente de GitHub endurecido (reintentos/backoff, paginación), paginación y orden en MCP |
| **Entregado** | v1.9 | Higiene de la base de observación: ciclo de vida honesto de sesiones, clasificación de `tool_result`, timestamps honestos (#16/#17/#18) |
| **Entregado** | v1.10 | **Eje Workspace — Fase A:** resolver `ruta → workspace`, atribución M:N sobre un `workspace.db` separado (#20) |
| **Entregado** | v1.11 | **Eje Workspace — Fase B:** watcher de filesystem — observa carpetas marcadas directamente, sin agente ni git; raíces opt-in + cursor de mtime en `workspace.db` (#21) |
| **Entregado** | v1.12 | **Eje Workspace — Fase C:** rollup del portafolio agnóstico a la señal (sesión + filesystem + git) + `delivery_candidate` (candidato con confianza); vista `/portfolio` que se lee al cargar (#22) |
| **Entregado** | v1.13 | **Inteligencia de portafolio — Etapa 1:** pliega las carpetas de harness de agentes sobre su proyecto real (cwd de sesión + decodificación validada) + agrupación jerárquica (subcarpetas/materiales anidados, dotfolders de config despriorizadas); `workspace_classification` aditiva, vista `/portfolio` agrupada (#24) |
| **Entregado** | v1.14 | **Inteligencia de portafolio — Etapa 2:** producción en el tiempo — tira de contribución por proyecto (sesiones/día por `created_at` honesto de ingesta), coloreada por agente, ordenada por recencia, selector 4d/semana/mes; esfuerzo = sesiones + días activos (no duración); conteo de entregables imagen/video; SVG inline (cero dependencias); arreglo del caret de proyectos hoja (#24) |
| **Entregado** | v1.15 | **Inteligencia de proyectos — Unidad 1: capa de outcome:** PRs mergeadas / issues cerradas / issues abiertas por proyecto canónico en la vista de producción (entrega autoritativa desde `github.db`, sólo lectura, sin distinguir personas) + flag opt-in explícito `[workspace] filesystem_monitoring` e indicador en el dashboard (sólo controla el monitoreo de carpetas, no el portafolio) (#27) |
| **Entregado** | v1.16 | **Inteligencia de proyectos — Unidad 2: estado derivado del proyecto:** por proyecto canónico un único chip de estado — 🟢 activo · 🟡 enfriándose · 🔵 entregado · 🟠 estancado · ⚪ pausado — que fusiona la actividad local (sesión/fs/git sobre relojes honestos, `_parse_ts`) con la capa de outcome de GitHub; `outcome_measurable` distingue sin git (no medible) de repo con 0 PRs (medible); presentado con su base auditable, nunca como un flag suelto; absorbe la vista de proyectos fríos (#25) (#28) |
| **Entregado** | v1.17 | **Inteligencia de proyectos — Unidad 3: jerarquía cliente/org:** un tercer nivel cliente → proyecto → materiales sobre el portafolio; cliente = org del git remote (sin distinguir mayúsculas/guiones bajos), escalera override → org de git → carpeta padre; orgs dueñas conocidas = nodos cliente (`client_orgs`, auto-sembradas), la org propia del dueño suelta (`personal_orgs`), orgs desconocidas en un cajón externos/referencia, `SHARED-WORKSPACE` como nodo compartido; esfuerzo + outcome + estado agregados al cliente (sin distinguir personas); empieza invisible hasta configurar una identidad de dueño; **cierra la épica #26** (absorbe la atribución de clientes de #24 Etapa 3) (#29) |
| **Entregado** | v1.18 | **Rediseño UX del portafolio — Parte A (layout):** la vista `/portfolio` recupera el espacio horizontal desperdiciado — la tira de producción llena su columna (reemplaza el SVG inline anclado a la izquierda), filas densas de una línea (~2–3× más proyectos por pantalla), nombres limpios (`github.com/` fuera, 1 línea + elipsis + tooltip), outcome como columna de primera clase con tres estados (PR mergeada / 0 real / sin repo no medible), encabezados de columna, estado derivado como punto inicial para escanear; sólo presentación (resolver/estado/outcome #27/#28/#29, SSE y enmascarado sin tocar), cero dependencias nuevas (#35) |
| **Entregado** | v1.19 | **Rediseño UX del portafolio — Parte B (gráficos + KPIs):** un espacio de resumen ejecutivo sobre la lista — una fila de KPIs (proyectos activos, PR mergeados all-time, entregados, estancados, clientes), una barra de distribución de estados (paleta de estado + ícono + etiqueta, nunca sólo color) más un histograma de recencia (`state.age_days`, relojes reales, tramos hoy/1–3d/4–7d/8–30d/>30d) en una tarjeta, y barras top por actividad / top por entrega (un solo tono + etiquetas directas); honestidad de tres estados en el gráfico de entrega (0 real ≠ no medible), paleta validada para evitar el trío categórico que falla (ΔE 14.2); sólo presentación (SVG inline sin dependencias; resolver/estado/outcome #27/#28/#29, SSE y enmascarado sin tocar) (#37) |
| **Entregado** | v1.20 | **Portafolio en vivo — atribución programada:** el daemon atribuye sesiones nuevas a workspaces de forma incremental (cursor `events.id` en `workspace.db`, que avanza sólo después de un commit exitoso) y refresca rollup/candidatos/clasificación ante atribuciones nuevas o cada hora, así `/portfolio` ya no queda viejo hasta un `mool workspace backfill` manual; toggle `[workspace] auto_attribution` (encendido por defecto, independiente de `filesystem_monitoring`); frescura (`last_attribution_at`) expuesta en la API de monitoreo; I/O de disco fuera del lock del store, clasificación escrita atómicamente; `events.db` sigue en sólo lectura (#39) |
| **Entregado** | v1.21 | **Codex en el portafolio + fechado por hora del evento:** el parser de Codex lee el formato actual `custom_tool_call` (`exec` JS / `apply_patch`, extracción sólo por regex, resuelta contra `workdir`, sin truncar); un fallback por cwd atribuye a su directorio de trabajo las sesiones de cualquier proveedor que no tocaron archivos (`via='cwd'`, reemplazado cuando aparece una arista de archivo); la actividad de sesión se fecha por el evento más temprano (`event_ts`, formatos mixtos → día UTC) en vez de la hora de atribución, con una re-derivación automática única de la historia; conteos de sesiones reconciliados desde las aristas (fs/git sin tocar) (#40, #42) |
| **Entregado** | v1.22 | **Frescura del portafolio + aislamiento de tests:** `/portfolio` muestra cuándo se actualizó por última vez ("actualizado hace X") y avisa cuando está viejo, fallando, apagado o esperando un reinicio del daemon (punto + texto, sin nombres/rutas, re-fetch liviano cada 60 s); la suite ya no puede abrir ni migrar el `~/.moolmesh` real (override del home antes de importar + guarda; tests con datos reales opt-in y de sólo lectura); el watcher de carpetas se detiene limpio al apagar (#43, #44) |
| **Entregado** | v1.23 | **Ingesta de historia completa:** un `mool backfill` real y reanudable importa todas las sesiones de Claude / Codex / Qwen fuera de la ventana en vivo de 12 h del daemon (idempotente, por lotes, `--dry-run`/`--since`/`--provider`); el daemon se pone al día después de estar caído sin inundar el SSE; `--reparse codex --yes` re-ingesta sesiones viejas de Codex con el parser actual (respaldo primero, transacción por sesión); los archivos placeholder sólo-nube se saltean sin disparar descargas; un flag `events.historical` mantiene la historia importada fuera del feed "recientes" (#45) |
| **Entregado** | v1.24 | **Portafolio honesto (auditoría #36):** cada proyecto fechado por sus propias aristas de atribución (reloj de actividad por arista) en vez de la última actividad de cualquier sesión que lo tocó; los totales incluyen subcarpetas/materiales anidados como el estado; los comandos de shell ya no se vuelven carpetas; filas de OpenCode del día de instalación fechadas por hora del evento; carpetas temporales/de sistema y app bundles pasan a "sin clasificar"; re-derivación automática única (#56, #57, #58, #61) |
| **Entregado** | v1.25 | **Proveedor Pi + plantilla de proveedores:** MoolMesh observa el agente Pi (parser JSONL consciente del árbol, atribución de archivos, tokens y costo, daemon/backfill/recuperación/CLI/MCP/dashboard); `docs/PROVIDERS.md` + un test de contrato de proveedor abaratan los proveedores nuevos; los comandos de shell nunca se guardan como rutas de archivo; las rutas internas de contenedor (`/app`…) son "sin clasificar"; "Actualizar" en el README con `--no-cache-dir` (#66, #64, #63) |
| **Entregado** | v1.26 | **Equipo y orden:** marca "· equipo" cuando sólo commits de otras personas mantienen caliente un proyecto (`[user] emails`, nada por persona expuesto); repos registrados pero inactivos plegados y "no medido"; orden por config local con `project_aliases` (incl. rutas de contenedor), `reference_containers`, `temporary_containers`; escalón de cliente por org mayoritaria; `mool repo sync --all-registered --all` con rótulos "desde <fecha>" mientras la historia es parcial (#36, #60, #64, #59) |
| **Entregado** | v1.27 | **Proveedor Antigravity CLI (7.º)**; OpenCode ya no pierde las respuestas en streaming (`mool backfill --reparse opencode`); **`mool daemon install`** (launchd / systemd `--user` / Programador de tareas) y un flag de datos viejos medido desde los datos, con rotación de `daemon.log` (1.27.2) (#74, #75, #78, #76) |
| **Entregado** | v1.28 | **Un solo día local** (`[user] timezone`, con DST) para digests, el rollup de workspaces y el portafolio, más la entrega de una ventana de tiempo; timestamps de OpenCode en UTC; robustez de la observación: lecturas en streaming, tope de texto completo por evento, respaldos que se podan solos, datos viejos guardados como historia por cualquier camino, ids de entrada del proveedor (1.28.1) (#81, #79, #52, #54, #62, #67) |
| **Entregado** | v1.29 | **Stats por PR** (+/-, archivos cambiados, issues cerradas como `owner/repo#n`) y `mool repo backfill-pr-stats`; `daemon stop` espera a que el proceso termine, apagado en menos de un segundo (1.29.1) (#80, #96) |
| **Entregado** | v1.30 | **Repos board** (backlogs sólo de issues, MCP `get_board_issues`), **repos sólo por remoto** (`repo add --remote`, `--owner`) con identidad por id de GitHub, alias de dueños, un registro de clientes compartido y repos excluidos (#93, #94, #95) |
| **Entregado** | v1.31 | **Export versionado de snapshots** (`mool snapshot export`, MCP `get_snapshot`, [`docs/schema/snapshot.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/snapshot.v1.md)); días de caída re-fechados; todos los módulos loguean bajo `hub.*` y `daemon start` espera un arranque lento (1.31.1–1.31.2) (#82, #101, #107, #108, #111) |
| **Entregado** | v1.32 | **Días trabajados:** la tira de producción cuenta una sesión en cada día local en que trabajó un proyecto (#114) |
| **Entregado** | v1.33 | Rama activa de sesiones en árbol en `mool export` y en los eventos de sesión MCP; `mool mcp setup antigravity`; las lecturas de `.git` nunca disparan descargas de la nube; workspaces huérfanos podados; arreglos de atribución de Codex (#67, #77, #52, #46, #47, #48, #49) |
| **Entregado** | v1.34 | Días trabajados junto a los toques en las vistas del rollup; rama activa de Qwen; los resultados de herramientas en paralelo vuelven a verse (1.34.1); una recuperación tras una caída cuenta en su propio día y `mool export` está completo (1.34.2); migraciones registradas en `hub.log` (1.34.3) (#122, #123, #127, #131, #132, #130, #136) |
| **Entregado** | v1.35 | **Desglose por persona, opt-in** (`[team]`) en el portafolio y los digests; también se lee **Antigravity de escritorio / IDE** (#83, #77) |
| **Entregado** | v1.36 | **Identidad de dispositivo y export de esfuerzo por dispositivo**, opt-in y denegado por defecto (`mool device`, `mool effort export`, [`docs/schema/effort.v1.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/schema/effort.v1.md)); el snapshot siempre nombra su zona (1.36.1) (#140, #146) |
| **Entregado** | v1.37 | **Observador de tmux:** panes locales/SSH de sólo lectura con estados de dos ejes (actividad + atención), ámbar de la regla A (la revisión vence a la 1 h) y `@mool-role` opcional, detección de preguntas, registro de patrones TOML por agente (`~/.moolmesh/tmux-patterns.toml`), tarjetas por categoría, frases por categoría y resúmenes de ventana desde servidores LLM OpenAI-compatibles configurables (locales u opt-in en la nube con `key_env`, `timeout`, `max_concurrent`, `local`), mapeo exacto/probable de agentes, eventos de "tú escribiendo" y 📨 indicación, panel en vivo de 24 h con filtros del lado del servidor, orden personalizado de pestañas (`POST /api/tmux/order`), colas redactadas y `mool tmux demo`; [`docs/TMUX.es.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.es.md) / [`docs/TMUX.md`](https://github.com/fmicalizzi/moolmesh/blob/main/docs/TMUX.md) |
| **Entregado** | v1.38 | **UX de `/tmux`:** tablero de atención como vista alternativa, columnas (auto/1–5) y densidad (cómoda/compacta/mínima) guardadas por navegador, atajos de teclado, búsqueda local y enlaces `#pane=`, tiempo en el estado para panes rojos/ámbar/trabajando, un panel en vivo más corto con chip de frases y transiciones agrupadas, y el panel en vivo ya no tapa el encabezado |
| **Entregado** | v1.39 | **`/api/tmux` para agentes:** filtros `?light=`, `?attention=1` y `?host=` con errores `400` claros, un JSON Schema en `/api/tmux/schema` (`schema_url`), filtrado compartido con la herramienta MCP, y las query strings ya no responden 404 en el daemon |
| **Entregado** | v1.40 | **MoolMesh como fuente de datos de coordinación:** tableros Projects v2 completos, referencias e historial de estados en `github.db`, `mool activity export` (`activity.v1` 1.1) y herramientas MCP de sólo lectura, tokens por dueño, modo contenedor; la cuota y el disco extra son opt-in en `[github]` (apagados por defecto, mismos o menos pedidos que 1.39.1); arreglos P0; v1.40.1 saltea los tableros sin cambios en la lectura por defecto (~4× menos puntos GraphQL) |
| **Entregado** | v1.41 | **Daily con modelos locales:** proveedor LLM de digests `qwen_local` (servidores de la tailnet o locales en orden, sin caer a otro proveedor), `mool digest backfill` para completar narrativas L3 pasadas, prompts en español que prohíben inventar y especular, continuidad semanal y enmascarado del prompt con `hide_project_names` y hacia proveedores no locales |
| **Entregado** | v1.42 | **Exportación de digests:** `mool digest export` escribe los digests ya guardados (nunca llama al LLM) como Markdown + JSON versionado `moolmesh.digest.v1` por repo y período, atómico e idempotente, enmascarado con `hide_project_names` |
| **Entregado** | v1.43 | **tmux para el Centro de Comando + identidad del Portfolio:** `role_label` por pane, resumen de ventana v2 (viñetas, texto largo, pending/revision, highlights; solo hechos), `mool tmux privacy-check` y `privacy_match = "segment"`, arreglos de identidad del Portfolio en lectura |
| **Entregado** | v1.44 | **Servidores LLM de nube para tmux:** `headers` por servidor, `session_header` estable por ventana o pane (hash con sal, sin nombres), `thinking_kwargs` (sin `chat_template_kwargs` a la nube por defecto), errores 429/403 legibles sin la clave |
| **Siguiente** | — | **Motor mool-ops**, un paquete complementario en su propio repo (`fmicalizzi/mool-ops`, privado hasta su primer release) que lee MoolMesh sólo por `mool snapshot export` y `mool effort export` (#84); está construido y validado con repos reales, y su primer release lo decide el owner ([Relación con mool-ops](#relación-con-mool-ops)). La división de contenedores (#30) se cerró como "no por ahora". La visibilidad de equipo a escala de organización sigue diferida a `v2.x`; el core sólo ofrece el desglose opt-in de `[team]`. |
| **Futuro** | v2.x | Workspace Fase D (entre máquinas, opt-in); agentes autónomos; observabilidad a escala de organización |

Consultá [ROADMAP.md](https://github.com/fmicalizzi/moolmesh/blob/main/ROADMAP.md) para planes detallados, preguntas abiertas y principios de diseño.

---

## Limitaciones

- **Óptimo en macOS, compatible con Linux** — macOS usa `kqueue` para detección instantánea; Linux usa polling (~1s)
- **Sin autenticación** — el dashboard se vincula a localhost. Usa un proxy inverso para acceso remoto
- **Diseño mono-usuario** — no está pensado para despliegues multi-usuario o en servidor
- **Python 3.11+** — utiliza `tomllib` de la biblioteca estandar
- **Solo GitHub Projects v2** — Projects clasicos (v1) no estan soportados
- **Limitaciones de Cursor** — Cursor no guarda timestamps por mensaje localmente (MoolMesh los aproxima desde la metadata del composer) y su esquema en disco es reverse-engineered, por lo que una actualización de Cursor puede reducir temporalmente la ingesta hasta ajustar el parser
- **Limitaciones de Antigravity** — se leen el CLI (`agy`) y el directorio de la app de escritorio / IDE (`~/.gemini/antigravity`), y una conversación presente en los dos se ingiere una sola vez (desde el del CLI); no se leen modelo, tokens, costo ni branch de git (el transcript no los trae de forma confiable), y el formato en disco no es una API documentada y el CLI publica varias versiones por semana, por lo que una actualización puede reducir temporalmente la ingesta hasta ajustar el parser (detalles en `docs/PROVIDERS.md`)

---

## Desarrollo

```bash
# Ejecutar todos los tests
pytest tests/ -v

# Ejecutar con cobertura
pytest tests/ -v --cov=hub
```

3500 tests. Cero dependencias externas. Python stdlib + SQLite.

Consulta [CONTRIBUTING.md](https://github.com/fmicalizzi/moolmesh/blob/main/CONTRIBUTING.md) para las guías de contribución.

---

## Licencia

[MIT](https://github.com/fmicalizzi/moolmesh/blob/main/LICENSE) — Tu telemetria es tuya.
