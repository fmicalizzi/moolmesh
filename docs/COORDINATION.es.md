# Datos de coordinación de GitHub — contrato `coordination.v1`

Versión del contrato: **1.0** (`COORDINATION_CONTRACT_VERSION` en
`hub/cache/git_store.py`). Cubre los datos que MoolMesh guarda en `github.db`
para la capa de coordinación: tableros Projects v2 completos, referencias
extraídas del texto de issues/PRs e historial de estados de GitHub. Los cambios
de esquema son las **migraciones 9, 10 y 11 de github.db**, todas aditivas. La 9
agrega una columna nueva nullable (`project_id` en `github_project_items`) y
cinco tablas nuevas; la 10 agrega la tabla de marca de jerarquía por elemento
(`github_issue_hierarchy_sync`) y una columna `status` en
`github_issue_event_sync` (las filas existentes quedan en `synced`); la 11
agrega `gone_reason` y `gone_at` en `github_issue_event_sync` (por qué y cuándo
se marcó `gone` un elemento) y `reason` en `github_issue_hierarchy_sync` (vacío
si la lectura salió bien, `not_found` si GitHub no devolvió la issue). No se
borra ni renombra ninguna columna existente, no se reescribe ninguna fila, y
los lectores previos (dashboard, MCP, `mool snapshot export`) conservan su
forma exacta y sus bytes.

Todo es **observación de solo lectura**: MoolMesh llama a GitHub sólo con GET y
consultas GraphQL, nunca escribe en GitHub.

## Configuración

```toml
# ~/.moolmesh/config.toml
[github]
reference_patterns = ["TKT#\\d+", "ACME-\\d+"]
```

`[github] reference_patterns` es una lista de expresiones regulares de Python
para códigos externos (tickets de otro tracker, códigos internos, …) que se
extraen de issues y PRs. Nada está hardcodeado: si la clave falta o está
vacía, no se generan referencias `external`. Las regex inválidas se ignoran con
un aviso en el log (`reference_patterns: patrón inválido …`). La clave se
escribe sólo si tiene contenido; un config sin ella no cambia al guardarse.

## 1. Tableros Projects v2 completos

### Qué se lee

- `projectsV2` se consulta con `first: 100` y se pagina hasta que
  `pageInfo.hasNextPage` es falso (antes tenía un tope de 10 proyectos). Una
  página con `hasNextPage: true` y cursor faltante o repetido deja la lista
  incompleta (`None`), así que no se poda nada.
- Los `fieldValues` de cada tarjeta se consultan con `first: 100` y se paginan
  por ítem (`node(id:) { ... on ProjectV2Item { fieldValues(first: 100,
  after:) } }`) cuando `hasNextPage` es verdadero.
- Cada valor de campo se guarda con su tipo: `single_select` (nombre; el campo
  `Status` se refleja en el `status` de la tarjeta), `iteration` (título, id de
  iteración, fecha de inicio, duración), `date` (fecha ISO), `number` (número)
  y `text` (texto).
- `GitHubClient.get_project_items(project_id, after)` sigue devolviendo
  `(items, end_cursor, has_next)`; cada ítem conserva sus claves previas y suma
  `fields: [{name, type, value, ...}]`. Un `node` `null`, vacío o sin una
  conexión `items`/`fieldValues` válida, y una página de items o `fieldValues`
  con `hasNextPage: true` y cursor faltante o repetido, son lecturas fallidas
  (`(None, None, False)`): se conserva el tablero anterior y se registra el
  fallo.
- `GitHubClient.get_project_by_owner_number(owner, number)` resuelve un Project
  v2 desde su URL (`github.com/orgs/<owner>/projects/<number>` o
  `github.com/users/<owner>/projects/<number>`), probando en la misma consulta
  GraphQL el campo de organización y el de usuario; `allow_partial` permite que
  la mitad que no corresponde al tipo de dueño venga nula.

### Tablas

| Tabla | Columnas | Notas |
|---|---|---|
| `github_projects` | `repo_id`, `project_id`, `owner`, `number`, `title`, `synced_at`; PK `(repo_id, project_id)` | Proyectos vinculados a cada repo. `GitStore.find_project_by_owner_number(owner, number)` busca por dueño (organización o usuario, sin distinguir mayúsculas) y número; `list_projects(repo_id)` lista los proyectos de un repo. |
| `github_project_items` | columnas viejas + **`project_id` TEXT NULL** | La lectura del tablero existente (`get_project_board`, `/api/github/board`) no cambia: mismas claves, mismo agrupado por `status`. `project_id` es `NULL` en las filas anteriores a la migración 9; esas filas viejas se podan sólo tras una lectura completa y correcta de todos los proyectos del repo. |
| `github_project_item_fields` | `repo_id`, `item_id`, `project_id`, `field_name`, `field_type`, `value`, `date_value`, `number_value`, `detail_json`; PK `(repo_id, item_id, field_name)` | Una fila por campo de cada tarjeta. `field_type` es `single_select`, `iteration`, `date`, `number` o `text`. Los campos de fecha llenan `date_value` (fecha ISO) y `value`; los numéricos llenan `number_value` y `value`; los detalles de iteración (`iteration_id`, `start_date`, `duration`) van en `detail_json`. Se borran con su tarjeta (`ON DELETE CASCADE`). |

`GitStore.list_project_items(repo_id)` lee las tarjetas con todos sus campos
para quien necesite el modelo completo.

### Tarjetas quitadas

Cada poll de un proyecto llama a `upsert_project_items(..., prune=True,
project_ids=[project_id])`: las tarjetas que estaban en el tablero antes y no
aparecen en esta lectura se borran de `github_project_items` (y sus filas de
campos). El tablero del dashboard/MCP deja de mostrarlas. **La historia no se
borra**: `github_issue_events` (sección 3) es una tabla independiente. El
borrado ocurre sólo tras una lectura completa de las tarjetas de ese proyecto:
si falla alguna página de ítems o de `fieldValues` de un ítem, o si la
paginación no puede continuar, las tarjetas anteriores de ese proyecto quedan
tal cual (un proyecto incompleto nunca se poda). Las tarjetas viejas con
`project_id IS NULL` (de antes de la migración 9) se podan recién cuando todos
los proyectos del repo se leyeron completos y bien; si falla algún proyecto del
repo, una lectura parcial también las conserva.

## 2. Referencias extraídas antes de recortar el cuerpo

La columna `github_issues.body` sigue guardando el cuerpo recortado a 500
caracteres (sin cambios). Las referencias se extraen del título, cuerpo y
comentarios **completos** antes de ese recorte (y de la API para
padre/sub-issues) hacia `github_references`:

| Columna | Significado |
|---|---|
| `repo_id` | Repo al que pertenece el elemento fuente. |
| `source_number` | Número de issue o PR donde aparece la referencia (o de quien es la jerarquía). |
| `source_field` | `title`, `body`, `comment` o `api` (sub-issue/parente desde GitHub, nunca desde texto). |
| `source_id` | Id del comentario para `comment`; vacío en los demás campos. |
| `ref_type` | `issue`, `cross_repo`, `url`, `closing`, `external`, `sub_issue` o `parent`. |
| `target_repo` | `owner/repo` calificado; las referencias relativas (`#12`) se califican con el repo fuente y los códigos externos lo dejan vacío. |
| `target_number` | Número destino de issue/PR; `0` para códigos externos. |
| `target_code` | Código externo encontrado (p. ej. `ACME-42`); vacío en el resto. |

Reglas de extracción (`hub/integrations/references.py`):

- `#123` → `issue` (relativo al repo donde aparece);
- `owner/repo#123` → `cross_repo`;
- `https://github.com/owner/repo/issues/123` y `.../pull/123` → `url`;
- palabras de cierre `close`, `closes`, `closed`, `fix`, `fixes`, `fixed`,
  `resolve`, `resolves`, `resolved` (sin distinguir mayúsculas, `:` opcional y
  `owner/repo` opcional) seguidas de `#n` → `closing`; el `#n` plano dentro de
  la misma frase no se guarda dos veces;
- cada coincidencia de `[github] reference_patterns` → `external`;
- padre y sub-issues → `parent` / `sub_issue` con `source_field = api`, desde
  `GitHubClient.get_issue_hierarchy` en lotes GraphQL de 25 (no desde texto);
- los comentarios salen de `GET /repos/{owner}/{repo}/issues/comments` (ETag en
  la primera página; comentarios de conversación de issues y PRs).

Las referencias de una fuente se reemplazan atómicamente en cada lectura
(`GitStore.replace_references`), así leer dos veces guarda las mismas filas y
un cuerpo/comentario editado elimina las referencias que ya no contiene. La
clave primaria es `(repo_id, source_number, source_field, source_id, ref_type,
target_repo, target_number, target_code)`.

El poll extrae las referencias de título/cuerpo de todos los ítems que trae el
poll de issues; pide los vínculos de jerarquía (padre/sub-issues, por API)
sólo para las issues pendientes en `github_issue_hierarchy_sync` (sin marca, o
con `synced_updated_at` distinto del `updated_at` de la issue), con tope de 50
issues por poll. `subIssues` se pagina en páginas de 100 con `pageInfo`/`after`
hasta que `hasNextPage` es falso (un cursor inválido o repetido falla el lote),
así que un padre con más de 100 sub-issues se lee completo. La marca se
escribe sólo tras procesar la issue con éxito; un pico que supera el tope —
incluidas las issues cacheadas antes de la migración 10 — se drena en los polls
siguientes, incluso cuando el poll de issues recibe `304`.
`GitStore.list_issues_missing_hierarchy` lista las pendientes (las más nuevas
primero). El sync completo (`mool repo sync --all`) extrae referencias de todas
las issues y comentarios que trae y pide la jerarquía de todas las issues,
marcándolas también. Una issue que GitHub no devuelve en absoluto en
`get_issue_hierarchy` (borrada o convertida en PR) se marca procesada con
motivo `not_found` en su `updated_at` actual, así sale de la lista de
pendientes en vez de consumir el tope de 50 por poll en cada poll; un lote
fallido (`None`) sigue sin marcar. `github_issue_hierarchy_sync` guarda
`repo_id`, `item_number`, `synced_updated_at`, `fetched_at` y `reason`;
`GitStore.get_issue_hierarchy_sync(repo_id, number)` lo lee de vuelta.
`GitStore.get_references(repo_id, source_number=None)` las lee de vuelta.

## 3. Historial de estados desde el timeline de GitHub

`GET /repos/{owner}/{repo}/issues/{number}/timeline` se pagina
(`per_page=100`; el poll tiene tope de 10 páginas, el backfill lee todas). Los
eventos normalizados se guardan en:

| Tabla | Columnas | Notas |
|---|---|---|
| `github_issue_events` | `repo_id`, `item_number`, `event_id`, `event_type`, `field`, `old_value`, `new_value`, `actor`, `occurred_at`, `fetched_at`; PK `(repo_id, item_number, event_id)` | `item_number` es el número de issue o PR. `event_type` es `closed`, `reopened` o `status_changed`. `field` es el nombre del campo del Project (normalmente `Status`) para los cambios de estado. `actor` es el login de GitHub. |
| `github_issue_event_sync` | `repo_id`, `item_number`, `event_count`, `fetched_at`, `status`, `gone_reason`, `gone_at`; PK `(repo_id, item_number)` | Marca que el timeline de un elemento fue leído, aunque no haya tenido eventos, para que el backfill se pueda reanudar. `status` es `synced` (la migración 10 deja así las filas existentes) o `gone` para elementos que GitHub responde 404/410 **tras confirmar que el repo se puede leer**: `gone_reason = not_found`, `gone_at` es el momento de la marca, y no se vuelven a pedir y se loguean una vez. Un repo que responde 403/404 a `GET /repos/{owner}/{repo}` es un problema de acceso: no se marca nada como `gone`, todo queda pendiente y se registra un aviso claro por repo y corrida. `gone_reason = access` o sin motivo (filas marcadas antes de la migración 11) se reintenta cuando el repo vuelve a responder: `GitStore.reset_issue_events_gone` los deja pendientes y `list_issue_events_gone(repo_id, retryable_only=True)` los lista. |

Mapeo de eventos:

| Evento del timeline | `event_type` | `old_value` → `new_value` |
|---|---|---|
| `closed` | `closed` | `open` → `closed` |
| `reopened` | `reopened` | `closed` → `open` |
| `project_v2_item_status_changed` | `status_changed` | estado/columna anterior → nuevo (cuando GitHub los da) |
| `moved_columns_in_project` | `status_changed` | `previous_column_name` → `column_name` |

Sólo se guardan esos eventos; los demás del timeline (labels, asignaciones, …)
se ignoran. `event_id` es el `id` del evento de GitHub cuando existe, si no un
`h:<sha1>` determinístico de los campos del evento, y las filas se insertan con
`INSERT OR IGNORE`: leer el mismo timeline dos veces nunca duplica una fila.
`occurred_at` sigue la misma convención ISO local-naive que el resto de los
timestamps de `github.db` (`_to_local_naive`).

El poll de issues lee el timeline de elementos nuevos o actualizados (tope de
20 por poll). Los elementos viejos ya cacheados se completan con:

```bash
mool repo backfill-issue-events [PATH | --all-registered] [--limit N]
```

Es reanudable (sólo pide elementos sin marca de sync, primero los más nuevos;
`--limit` por defecto 100) y sale con código distinto de cero si falla algún
elemento o un chequeo de acceso al repo. Antes de marcar elementos como `gone`
chequea el repo una vez por corrida (`GET /repos/{owner}/{repo}`): un 403/404
deja todo pendiente, se reporta una vez para ese repo y no hace fallar la
corrida (exit 0 si no falló nada más); cualquier otro fallo del chequeo del
repo (p. ej. 500) se reporta como repo fallido y sale 1. Un 404/410 de un
elemento de un repo legible lo marca `gone` con motivo `not_found`: no se pide
más y no hace fallar la corrida; 403/429 se tratan como transitorios (sin
marca) y quedan pendientes para reintentar después. Cuando el repo vuelve a
responder, las filas `gone` reintentables (`access` o una fila vieja sin
motivo) se resetean y se vuelven a leer. `GitStore.get_issue_events` lee la
historia y `list_issues_missing_events` lista los pendientes.

## 4. Un token de GitHub por dueño (cambio 4 de E20)

```toml
# ~/.moolmesh/config.toml
[github.tokens]
acme = "file:/run/secrets/acme"      # se lee de un archivo
globex = "env:GLOBEX_GITHUB_TOKEN"   # se lee de una variable de entorno
```

`[github.tokens]` asocia un dueño de GitHub (organización **o** usuario,
comparado sin distinguir mayúsculas) con su token. Cada valor es `file:RUTA`
(contenido del archivo, sin espacios), `env:VAR` (valor de la variable) o un
literal. El cliente elige el token según el dueño del repo en cada ruta REST y
variable GraphQL (`/repos/<owner>/...`, `/orgs/<owner>/...`,
`/users/<owner>/...`, variables `owner` / `login`, e ids de Projects v2
recordados desde su repo). **Fallback:** un dueño sin entrada — o cuya entrada
está vacía/ilegible — usa el token único global exactamente como antes
(`[github] token`, `GITHUB_TOKEN_FILE`/`GITHUB_TOKEN`, `gh auth token`). No se
reescribe ninguna configuración. Los valores nunca se loguean ni se imprimen;
una entrada ilegible loguea sólo el nombre del dueño. `mool doctor` imprime
`GitHub tokens by owner: acme, globex` (sólo nombres, sólo dueños que
resuelven) junto a la línea del token global.

## 5. Commits de repos seguidos sin clonar (cambio 6 de E20)

```toml
[github]
remote_commits = true
```

Opt-in, **apagado por defecto**. Cuando se enciende, el harvester de GitHub
lee los commits de la **rama por defecto** de los repos `kind = "remote"`
(seguidos por API, sin clon local) con `GET /repos/{owner}/{repo}/commits`
(paginado, 100 por página, ETag en la primera página; el nombre de la rama por
defecto se lee una vez con `GET /repos/{owner}/{repo}`). El token necesita el
permiso **Contents: read**; sin él GitHub responde 403/404 y el sync
simplemente deja esos repos sin commits de API.

Los commits se guardan en la tabla existente `git_commits` (sin migración
nueva): sha, nombre/email del autor, timestamp local-naive normalizado,
asunto, flag de merge, nombre de la rama por defecto, referencias a issues y
detección de Co-Authored-By, mismos campos que un clon local.
`UNIQUE(repo_id, sha)` + `INSERT OR IGNORE` hace idempotentes los polls
repetidos. Los repos clonados (`kind` `code`, o cualquier repo con clon local)
nunca se piden por API, así que sus commits no se duplican; el poll corre en el
loop de milestones (cada 60 s) detrás del flag.

## 6. Herramientas MCP locales de sólo lectura y producción sólo con GitHub (cambio 9 de E20)

Los datos nuevos de coordinación se exponen con **herramientas MCP locales por
stdio y de sólo lectura** (sin transporte de red; eso es un cambio aparte) en
`hub/mcp_server.py`:

| Herramienta | Lee | Filtros / forma |
|---|---|---|
| `get_github_projects` | `github_projects`, `github_project_items`, `github_project_item_fields` | `repo`, `project_id`, `owner`, `number`; tarjetas con `fields` tipados (`single_select`, `iteration`, `date`, `number`, `text`); tarjetas paginadas (`limit` 1–500, `offset`) con `total`, `total_projects`, `returned`, `has_more`, `next_offset` |
| `get_github_references` | `github_references` | `repo` fuente, destino `target_repo` / `target_number` / `target_code`, más `ref_type`, `source_number`, `source_field`; paginada igual |
| `get_github_issue_events` | `github_issue_events` | `repo`, `issue_number`, rango de días locales `since`/`until` (YYYY-MM-DD en la zona `[user] timezone`), `event_type`; más antiguos primero dentro de cada repo/issue, `occurred_at` en UTC `…Z`; paginado |
| `get_activity` | el documento `activity.v1` | los mismos filtros que `mool activity export` (`since`, `until`, lista `repo`, `allow_incomplete`), con la misma salida |

Las cuatro devuelven un dict y traen `stale_server` / `freshness` como las
herramientas MCP de GitHub existentes. Con `hide_project_names`, los labels
visibles de repo/org/tablero (y los destinos de cierre en `activity.v1`) se
enmascaran con `masked_label`; no se agrega desglose por persona
(`[team] per_contributor` sigue rigiendo `get_portfolio_production`). Una
`github.db` faltante o sin migrar, un repo desconocido o excluido, fechas
inválidas y un período no cubierto devuelven un resultado vacío con `reason` (y
`note` en `activity.v1`) en lugar de lanzar una excepción. Los repos excluidos
nunca se muestran.

La **vista de producción** (`get_portfolio_production` MCP y
`/api/workspace/portfolio/production`) ahora incluye cada repo seguido con
issues/PRs cacheados de GitHub, aunque no tenga sesiones locales de agentes
(incluidos los contenedores `github_only`, donde `workspace.db` no tiene
sesiones o no existe). Esas filas traen `sessions: 0`, el outcome real histórico
y de la ventana, y la marca explícita `sessions_measurable: false` /
`sessions_basis: "no_local_sessions"`. Las filas de proyectos con sesiones
locales conservan exactamente su forma anterior.

## 7. Pantalla de coordinación del dashboard (`/coordination`)

Una pantalla **de solo lectura** y aditiva que muestra los datos de
coordinación ya guardados en `github.db`: los tableros Projects v2 y cada
campo de sus tarjetas, vencidos de tarjetas e issues abiertas, avance de
épica → sub-issues, historial de estados y las referencias extraídas. No
escribe, no abre `events.db` ni envía SSE, y no cambia ninguna pantalla
existente (las seis páginas actuales sólo suman un enlace «Coordinación» en
su barra de navegación).

- **Página:** `GET /coordination` sirve el `hub/dashboard/static/coordination.html`
  autocontenido.
- **API JSON:** `GET /api/coordination/overview` (alias `GET
  /api/coordination`) devuelve todas las secciones; `GET
  /api/coordination/boards`, `/overdue`, `/history`, `/references`, `/epics`
  y `/activity` devuelven una sección más filtros, resumen y motivos. Aplica
  el mismo chequeo de Host que el resto del dashboard (421 con Host rechazado,
  sin CORS comodín).
- **Fuente de datos:** la API JSON reutiliza los lectores MCP de solo lectura
  (`_get_github_projects`, `_get_github_references`,
  `_get_github_issue_events` y `_get_activity`) en lugar de duplicar SQL. Una
  `github.db` faltante, sin migrar o vacía devuelve HTTP 200 con listas vacías
  y un `reason` que explica por qué; los parámetros inválidos devuelven HTTP
  400 con `error`, `param` y `accepted` (como `/api/tmux`).
- **Filtros:** `repo` (`owner/name`) **u** `owner` (mutuamente excluyentes;
  mandar ambos es 400), `board` (id de Project v2) y `days` (1–365, 30 por
  defecto; ventana de días locales que termina hoy para el historial de
  estados y `activity.v1`).
- **Secciones:**
  - **Tableros** — tableros (`github_projects`) con sus tarjetas
    (`github_project_items`) y campos tipados (`github_project_item_fields`:
    fecha, número, iteración, single select, texto).
  - **Vencidos** — tarjetas con un campo de fecha comprometida anterior a hoy
    cuyo elemento sigue abierto (estado desde `activity.v1`, si no desde el
    estado de la tarjeta), más issues abiertas con la fecha límite del
    milestone pasada. La fecha de la tarjeta sale del campo de vencimiento /
    fecha comprometida del tablero; los campos de inicio y cierre se ignoran.
  - **Épicas** — issues padre a partir de referencias API `sub_issue` con cada
    sub-issue y avance cerradas/total (estado desde `activity.v1`, eventos del
    timeline y luego estado de la tarjeta; lo desconocido cuenta como
    abierta).
  - **Historial de estados** — los `github_issue_events` más nuevos dentro de
    la ventana de días, con campo, valor anterior/nuevo, actor y hora UTC
    (hasta 200 mostrados; `history_total` trae el total).
  - **Referencias** — referencias extraídas con origen, tipo
    (`closing`/`issue`/`cross_repo`/`url`/`external`/`sub_issue`/`parent`),
    destino y una pista `relation` (`pr_to_issue`, `issue_to_issue`, `other`).
    La pantalla muestra las primeras 500 referencias; `references_total` en el
    resumen trae el total real y un filtro por owner suma el total de cada uno
    de sus repos.
- **Privacidad:** todas las secciones se arman con `hide_project_names`
  aplicado (labels de repo, owner y tablero enmascarados con `masked_label`) y
  los repos excluidos nunca aparecen. Con `[team] per_contributor` apagado
  (por defecto) no se exponen personas: los actores del historial y los
  autores/assignees de `activity.v1` se reemplazan por `persona` (o quedan
  vacíos). Con `per_contributor = true` conservan su login. La página arma
  nodos del DOM con `textContent`/`setAttribute` a través de `escapeHtml` y
  nunca asigna `innerHTML` con datos.

La sección se implementa en `hub/dashboard/coordination.py` y se prueba en
`tests/test_coordination_dashboard.py` (rutas y chequeo de Host, guardia
estática sin `innerHTML`, enmascarado, base vacía/sin migrar, filtros y 400).

## Compatibilidad

- `mool snapshot export` / `snapshot.v1` no cambia: misma versión de esquema
  (`1.0`), mismos campos, mismos bytes para los mismos datos. Las tablas nuevas
  y las columnas de las migraciones 10 y 11 no se leen allí y ninguna columna
  existente cambia.
- Los endpoints del dashboard y las herramientas MCP conservan sus formas; las herramientas MCP nuevas, la pantalla `/coordination` y sus endpoints `/api/coordination/*`, el enlace «Coordinación» en las seis páginas existentes, y los campos `sessions_measurable`/`sessions_basis` en las filas de producción sólo con GitHub son aditivos.
- `mool-ops` no se ve afectado (sólo consume los exports de snapshot y
  effort).
- Las tablas nuevas caen en cascada al quitar un repo (`mool repo remove`),
  como los datos de repo ya existentes.
