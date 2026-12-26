# Datos de coordinación de GitHub — contrato `coordination.v1`

Versión del contrato: **1.1** (`COORDINATION_CONTRACT_VERSION` en
`hub/cache/git_store.py`). Cubre los datos que MoolMesh guarda en `github.db`
para la capa de coordinación: tableros Projects v2 completos (vinculados a
repos y por dueño), referencias extraídas del texto de issues/PRs e historial
de estados de GitHub (timeline REST, eventos de estado de Projects por GraphQL
y diffs de poll de campos de opción). Los cambios de esquema son las
**migraciones 9, 10, 11, 12, 13 y 14 de github.db**, todas aditivas. La 9 agrega
una columna nueva nullable (`project_id` en `github_project_items`) y cinco
tablas nuevas; la 10 agrega la tabla de marca de jerarquía por elemento
(`github_issue_hierarchy_sync`) y una columna `status` en
`github_issue_event_sync` (las filas existentes quedan en `synced`); la 11
agrega `gone_reason` y `gone_at` en `github_issue_event_sync` (por qué y cuándo
se marcó `gone` un elemento) y `reason` en `github_issue_hierarchy_sync` (vacío
si la lectura salió bien, `not_found` si GitHub no devolvió la issue); la 12
agrega `content_repo` en `github_project_items` (owner/repo del contenido de la
tarjeta), `project_id` y `source` en `github_issue_events` (tablero y
procedencia `timeline`/`graphql`/`diff`; las filas existentes quedan en
`timeline`/vacío) y `status_fetched_at` en `github_issue_event_sync` (marca del
historial de estados por GraphQL); la 13 agrega `read_failures`,
`last_read_error`, `last_failure_at` y `last_read_ok_at` en `github_projects`
(estado de fallos de lectura del tablero); la 14 agrega `project_updated_at` en
`github_projects` (último `ProjectV2.updatedAt` visto en una lectura completa
de tarjetas). No se borra ni renombra ninguna columna existente, no se reescribe ninguna fila, y los lectores previos
(dashboard, MCP, `mool snapshot export`) conservan su forma exacta y sus bytes.

Todo es **observación de solo lectura**: MoolMesh llama a GitHub sólo con GET y
consultas GraphQL, nunca escribe en GitHub.

**MoolMesh como fuente de datos de coordinación.** MoolMesh puede servir como
fuente local de sólo lectura de datos de coordinación para un consumidor
externo (por ejemplo un centinela que corre en otro lado): guarda este dataset
en `github.db` y lo expone mediante `mool activity export` (`activity.v1` 1.1)
y las herramientas MCP de sólo lectura de §6, bajo este contrato. Todo lo que
gasta cuota o disco extra de GitHub está **apagado por defecto**
(`[github] board_fields`, `status_history`, `references` y `remote_commits`);
con los defaults el daemon mantiene la lectura lite de Projects de 1.39.1 y
pide a GitHub lo mismo o menos que en 1.39.1. El dataset completo se prende por
función (ver Configuración y cada sección).

## Configuración

```toml
# ~/.moolmesh/config.toml
[github]
# Datos de coordinación: todo opt-in y apagado por defecto (criterio B)
board_fields = false                   # tableros Projects v2 completos: campos tipados, por dueño, content_repo (false por defecto)
status_history = false                 # timeline REST + historial de estados GraphQL + diffs de campos de opción (false por defecto)
references = false                     # referencias de título/cuerpo/comentarios + poll de comentarios + jerarquía (false por defecto)
remote_commits = false                 # commits de la rama por defecto de repos remotos (false por defecto)
reference_patterns = ["TKT#\\d+", "ACME-\\d+"]
project_interval_seconds = 60          # cadencia del poll de Projects (60 por defecto)
project_full_refresh_minutes = 30      # lectura completa de seguridad (30 por defecto; 0 la desactiva)
issues_interval_seconds = 60           # cadencia del poll de issues/PRs (60 por defecto)
milestones_interval_seconds = 60       # cadencia del poll de milestones (60 por defecto)
min_remaining = 0                      # pausa REST por debajo de esta cuota (0 = nunca)
```

**Opt-in de coordinación (apagado por defecto).** Un usuario con la config por
defecto pide a GitHub lo mismo o menos que en 1.39.1: con las tres opciones
apagadas el daemon lee Projects en la forma lite de 1.39.1 (sólo tableros
vinculados al repo, `Status` entre los primeros 10 `fieldValues`, sin campos
tipados ni `content_repo`), no pide comentarios, jerarquía, timeline ni
historial de estados GraphQL, no escribe referencias, eventos ni marcas de
sync, y `repo sync --all` no rellena referencias ni jerarquía. Los arreglos de
cuota de §1 y §7 (caché de listas de repos, dedupe por ciclo, ETag/corte de
paginación, guardia GraphQL) siguen activos. Para el centinela, prender las
tres:

```toml
[github]
board_fields = true     # tableros completos: campos tipados, tableros por dueño, content_repo, diffs
status_history = true   # timeline REST + estado GraphQL + diffs; backfill-issue-events sigue siendo manual
references = true       # referencias de título/cuerpo/comentario + poll de comentarios + jerarquía padre/sub-issue
```

- `board_fields = true` — tableros Projects v2 completos (§1): cada campo con
  su tipo, tableros por dueño, `content_repo` y poda de tarjetas quitadas. El
  salteo en lote por `ProjectV2.updatedAt` y la lectura completa periódica de
  seguridad aplican tanto a esta lectura como a la lite por defecto. Costo con
  tableros: ~1 pt/ciclo por el lote `updatedAt` más ~6 pts/h por lista de repo
  (cacheada 10 min) más las tarjetas que cambian; escenario de 50 repos y 22
  tableros: ~586–610 pts/h. Apagado: lectura lite de 1.39.1 (dedupe entre
  repos vinculados, listas cacheadas 10 min, tableros sin cambios saltados por
  `updatedAt`), sin descubrimiento por dueño ni campos tipados.
- `status_history = true` — historial de estados (§3): timeline REST por
  elemento nuevo/editado (tope 20/poll por repo), historial de `Status` por
  GraphQL, diffs de poll de campos de opción, `github_issue_events` /
  `github_issue_event_sync`. El comando manual `mool repo
  backfill-issue-events` nunca corre solo. Apagado: sin lecturas de
  timeline/status, sin diffs ni eventos; el comando sigue disponible. Los
  diffs de campos de opción también necesitan `board_fields = true` (la
  lectura lite no tiene campos tipados); sin eso sólo se registran eventos de
  timeline/GraphQL.
- `references = true` — referencias y comentarios (§2): referencias del
  título/cuerpo completo antes de recortar, poll de comentarios (ETag) y
  jerarquía padre/sub-issue (50 issues/poll por repo); `repo sync --all` las
  completa. Apagado: no se piden, guardan ni backfillean referencias,
  comentarios ni jerarquía.
- `remote_commits = true` — commits de repos remotos sin clon (§5).

`[github] reference_patterns` es una lista de expresiones regulares de Python
para códigos externos (tickets de otro tracker, códigos internos, …) que se
extraen de issues y PRs con `references = true`. Nada está hardcodeado: si la
clave falta o está vacía, no se generan referencias `external`. Las regex
inválidas se ignoran con un aviso en el log (`reference_patterns: patrón
inválido …`). La clave se escribe sólo si tiene contenido; un config sin ella
no cambia al guardarse.

`[github] project_interval_seconds` fija la cadencia del poll de Projects en
segundos (`60` por defecto, igual que antes; valores `<= 0` o no numéricos
vuelven a 60). `[github] project_full_refresh_minutes` fija cada cuántos
minutos se hace una lectura completa de seguridad de las tarjetas (`30` por
defecto; `0` desactiva la lectura completa periódica y confía sólo en el
chequeo de `updatedAt`; aplica a la lectura lite y a la de
`board_fields = true`).
`[github] issues_interval_seconds` (`60` por defecto; antes `15`) y
`[github] milestones_interval_seconds` (`60` por defecto) fijan las cadencias
de los polls REST. `[github] min_remaining` (`0` por defecto, nunca pausa) es
el piso de cuota REST de §7. Las claves son opcionales y `save_config` las
escribe sólo si difieren de su valor por defecto (`board_fields`,
`status_history`, `references` y `remote_commits` sólo si son `true`).

## 1. Tableros Projects v2 completos

**Opt-in:** se prende con `[github] board_fields = true` (`false` por defecto). Apagado, el daemon mantiene la lectura lite de 1.39.1: sólo tableros vinculados al repo, `Status` entre los primeros 10 `fieldValues`, sin campos tipados ni `content_repo`, sin descubrimiento por dueño ni poda. El salteo en lote por `updatedAt` y la lectura completa periódica de seguridad aplican tanto a la lite como a la lectura completa (la lite no agrega nada más).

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
  y `text` (texto). `hide_project_names` enmascara los labels visibles de
  tablero/repo/dueño en las superficies de lectura, no el contenido de un campo
  `text` (el texto libre puede nombrar a un cliente); los datos quedan en el
  `github.db` local.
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
- `GitHubClient.get_owner_projects_v2(owner)` lista todos los Projects v2 de
  una organización o usuario (`organization(login).projectsV2` y
  `user(login).projectsV2`, `first: 100`, paginado con `pageInfo`/`after`),
  incluso tableros sin vínculo a ningún repo. Los dos dueños se consultan en una
  sola query con `allow_partial` (el tipo que no corresponde viene nulo); una
  página fallida o un cursor faltante/repetido devuelve `None` para no podar
  nada. El harvester los descubre por cada dueño de repo cada 10 min
  (`OWNER_PROJECTS_TTL` = 600 s; una lista fallida se reintenta a los 60 s) y
  adjunta un proyecto de dueño sin vínculo a su repo hogar (el primer repo que
  lo consulta; si está vinculado a varios, el `repo_id` vinculado menor),
  consultando sus tarjetas una sola vez en vez de una por repo.
- **Un tablero, una lectura de tarjetas por ciclo.** Primero se descubre para
  todos los repos; los proyectos del ciclo se deduplican por `project_id`, así
  un tablero vinculado a varios repos se pagina una vez (`get_project_items`) y
  sus tarjetas se guardan en la copia de cada repo vinculado (se asocian a cada
  repo de `github_projects`). Sólo la copia hogar (el `repo_id` vinculado menor)
  emite los eventos `diff` de campos de opción; las otras copias nunca los
  duplican.
- **Saltar tableros sin cambios (`updatedAt`), en ambas lecturas.** Antes de paginar `items`, el
  harvester hace una consulta barata en lote por token con
  `nodes(ids: [...]) { ... on ProjectV2 { id updatedAt } }` (hasta 100 ids por
  consulta; `GitHubClient.get_projects_updated_at`), medida en **1 punto** para
  los 22 tableros (`nodeCount: 22`). Si el `updatedAt` del tablero coincide con
  el `project_updated_at` guardado por su última lectura completa (migración
  14), no se leen sus tarjetas (la lectura lite guarda la misma línea base y
  `last_read_ok_at`); un id faltante, un chequeo en lote fallido, un tablero
  con fallos de lectura, uno con una copia de repo recién vinculada o uno sin
  línea base fuerzan la lectura. `ProjectV2.updatedAt` se
  verificó de solo lectura contra GitHub para los 22 tableros de la copia local
  de la base: los 16 tableros con historial `status_changed` conocido
  tenían `updatedAt` igual o hasta 2 s antes que su último `status_changed`
  (10 posteriores, 1 un segundo después, 4 un segundo antes y 1 dos segundos
  antes — ninguno más atrás), y los dos eventos más recientes coincidieron con
  el `createdAt` del timeline vivo, así que mover una tarjeta de columna
  (editar el campo `Status`) avanza `updatedAt`; los otros 6 tableros también
  tenían `updatedAt` reciente. Las ediciones de otros campos no están en ese
  historial; la lectura completa de seguridad cada 30 minutos cubre cualquiera
  que no haya avanzado `updatedAt`.
- **Lectura completa periódica de seguridad.** Independiente de `updatedAt`,
  cada tablero se lee completo cada `[github] project_full_refresh_minutes`
  (30 minutos por defecto; se mide con `last_read_ok_at`; `0` la desactiva;
  aplica a la lite y a la lectura completa), así
  una señal que GitHub no avance (o una edición de campo no vista) se recupera
  dentro de esa ventana. Una lectura completa fallida o incompleta conserva
  igual las tarjetas anteriores y cuenta el fallo como antes.
- El repo del contenido de cada tarjeta (`Issue.repository.nameWithOwner` /
  `PullRequest.repository.nameWithOwner`) se lee como `content_repo` y se
  guarda en `github_project_items`; las tarjetas con contenido de otro repo
  conservan su identidad en vez de atribuirse al repo del tablero.
- **Cuota GraphQL y lecturas fallidas del tablero.** El poll de Projects es el
  mayor consumidor del presupuesto GraphQL de 5.000 puntos/hora. Con el diseño
  anterior (listas por repo cacheadas 10 min, tarjetas de cada tablero leídas
  cada 60 s, un tablero vinculado a varios repos leído una vez por repo
  vinculado) el escenario de W2 de 50 repos y 22 tableros costaba **7.200
  puntos/hora** con ciclo de 60 s (3.000 de listas por repo + 300 de listas por
  dueño + 6.600 de 55 páginas de tarjetas × 2 puntos); con la cadencia real de
  ~17 barridos/hora eran **~2.300–2.700 puntos/hora**, igual una porción grande
  del token compartido con `:5200`. Las listas de proyectos vinculados a cada
  repo se cachean 10 min por repo (`REPO_PROJECTS_TTL`; una lista fallida se
  reintenta en el ciclo siguiente), las de dueño 10 min (`OWNER_PROJECTS_TTL`,
  fallos 60 s), cada tablero se lee una vez por ciclo en vez de una por repo
  vinculado, los tableros sin cambios se saltan con el chequeo de `updatedAt`
  de 1 punto, y se fuerza una lectura completa cada 30 min. Costos medidos de
  solo lectura con `rateLimit(dryRun: true)`: `repository.projectsV2` **1**,
  `organization/user.projectsV2` **1**, `nodes(ids: [22]) { updatedAt }` **1**
  (`nodeCount: 22`), una página de `items` **2** (`nodeCount: 10.600`),
  historial de estados **1**.
  **Costo después** en el mismo escenario de 50 repos / 22 tableros con el
  ciclo por defecto de 60 s (~60 ciclos/hora): listas por repo 50 × 6 =
  300/h; listas por dueño 5 × 6 = 30/h; chequeo de `updatedAt` 1 × 60 = 60/h;
  lectura completa periódica 2/h × 49 llamadas de página (48 páginas únicas de
  tarjetas más un tablero vacío, 2 puntos cada una) = 196/h (o 220/h con las 55
  páginas de W2) → **~586–610 puntos/hora**, debajo de 800 con margen para
  tableros cambiados (el primer ciclo tras actualizar/desplegar lee cada
  tablero una vez: 49 llamadas ≈ 98 puntos). Un tablero cambiado suma
  sólo sus propias páginas cuando se mueve su `updatedAt`; con
  `project_interval_seconds = 900` (cadencia de 15 minutos) el mismo escenario
  cuesta ~**444 puntos/hora** (200 listas por repo + 20 listas por dueño + 4
  `updatedAt` + 220 de lectura completa).
  `GitHubClient.graphql` detecta errores GraphQL `RATE_LIMIT` y la cabecera
  `remaining: 0` por token, recuerda la hora de reinicio
  (`graphql_blocked_seconds`, `graphql_remaining`, `graphql_last_error`, nunca
  se loguea el token), devuelve `None` sin hacer más pedidos hasta el reinicio
  y registra la causa una vez; el loop de Projects espera el reinicio en vez de
  reintentar cada tablero cada minuto y respeta
  `[github] project_interval_seconds`. Cada lectura fallida o incompleta suma
  `read_failures`, guarda el motivo y la hora (`last_read_error`,
  `last_failure_at`) en las filas de `github_projects` del proyecto y conserva
  las tarjetas anteriores; una lectura completa reinicia el contador y registra
  `last_read_ok_at` y `project_updated_at`. `activity.v1` lo exporta como
  `freshness.boards` más una nota, sin tocar `freshness.complete`.

### Tablas

| Tabla | Columnas | Notas |
|---|---|---|
| `github_projects` | `repo_id`, `project_id`, `owner`, `number`, `title`, `synced_at`, **`read_failures` INTEGER NOT NULL DEFAULT 0**, **`last_read_error` TEXT NOT NULL DEFAULT ''**, **`last_failure_at` TEXT**, **`last_read_ok_at` TEXT**, **`project_updated_at` TEXT**; PK `(repo_id, project_id)` | Proyectos vinculados a cada repo más los proyectos por dueño adjuntos a su repo hogar. `GitStore.find_project_by_owner_number(owner, number)` busca por dueño (organización o usuario, sin distinguir mayúsculas) y número; `list_projects(repo_id)` lista los proyectos de un repo; `get_project_home(project_id)` devuelve el `repo_id` vinculado menor; `get_project_links(project_id)` devuelve cada copia de repo vinculada con su estado de fallo/lectura; `record_project_read_failure`/`record_project_read_success`, `get_project_read_state` y `list_failed_projects` manejan el estado de fallos de lectura de la migración 13 (`record_project_read_success` además guarda `project_updated_at`, migración 14); `has_project_items`/`copy_project_items` copian tarjetas entre repos vinculados cuando un tablero saltado gana una copia. `upsert_projects` conserva ese estado. |
| `github_project_items` | columnas viejas + **`project_id` TEXT NULL** + **`content_repo` TEXT NOT NULL DEFAULT ''** | La lectura del tablero existente (`get_project_board`, `/api/github/board`) no cambia: mismas claves, mismo agrupado por `status`. `project_id` es `NULL` en las filas anteriores a la migración 9; esas filas viejas se podan sólo tras una lectura completa y correcta de todos los proyectos del repo. `content_repo` es el `owner/repo` del contenido de la tarjeta (`''` en borradores y filas anteriores a la migración 12). |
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

**Opt-in:** se prende con `[github] references = true` (`false` por defecto). Apagado, no se piden ni guardan referencias, comentarios, lectura de jerarquía ni backfill.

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

## 3. Historial de estados desde el timeline de GitHub, GraphQL y diffs del tablero

**Opt-in:** se prende con `[github] status_history = true` (`false` por defecto). Apagado, no se leen timeline ni historial de estados por GraphQL y no se escriben eventos diff; `mool repo backfill-issue-events` sigue siendo un comando manual que nunca corre solo.

`GET /repos/{owner}/{repo}/issues/{number}/timeline` se pagina
(`per_page=100`; el poll tiene tope de 10 páginas, el backfill lee todas). Los
eventos normalizados se guardan en:

| Tabla | Columnas | Notas |
|---|---|---|
| `github_issue_events` | `repo_id`, `item_number`, `event_id`, `event_type`, `field`, `old_value`, `new_value`, `actor`, `occurred_at`, `fetched_at`, **`project_id` TEXT NOT NULL DEFAULT ''**, **`source` TEXT NOT NULL DEFAULT 'timeline'**; PK `(repo_id, item_number, event_id)` | `item_number` es el número de issue o PR. `event_type` es `closed`, `reopened` o `status_changed`. `field` es el nombre del campo del Project (normalmente `Status`, o un campo de opción de un diff de poll) para los cambios de estado. `actor` es el login de GitHub (`NULL` en un diff de poll). `project_id` es el id de nodo de Projects v2 para cambios de estado; `source` es `timeline`, `graphql` o `diff` (las filas existentes quedan en `timeline`). |
| `github_issue_event_sync` | `repo_id`, `item_number`, `event_count`, `fetched_at`, `status`, `gone_reason`, `gone_at`, **`status_fetched_at` TEXT**; PK `(repo_id, item_number)` | Marca que el timeline de un elemento fue leído, aunque no haya tenido eventos, para que el backfill se pueda reanudar. `status` es `synced` (la migración 10 deja así las filas existentes) o `gone` para elementos que GitHub responde 404/410 **tras confirmar que el repo se puede leer**: `gone_reason = not_found`, `gone_at` es el momento de la marca, y no se vuelven a pedir y se loguean una vez. Un repo que responde 403/404 a `GET /repos/{owner}/{repo}` es un problema de acceso: no se marca nada como `gone`, todo queda pendiente y se registra un aviso claro por repo y corrida. `gone_reason = access` o sin motivo (filas marcadas antes de la migración 11) se reintenta cuando el repo vuelve a responder: `GitStore.reset_issue_events_gone` los deja pendientes y `list_issue_events_gone(repo_id, retryable_only=True)` los lista. `status_fetched_at` registra una lectura exitosa del historial de estados por GraphQL (migración 12); las filas de sync viejas lo dejan en `NULL` para que el backfill de estados las tome. |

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

Caminos adicionales del historial de Projects v2 (migración 12):

- **`ProjectV2ItemStatusChangedEvent` por GraphQL (`source = "graphql"`)**:
  por cada elemento cuyo timeline se lee, `GitHubClient.get_issue_status_history`
  consulta los `timelineItems` de la issue **o** del pull request filtrados a
  `PROJECT_V2_ITEM_STATUS_CHANGED_EVENT` (paginado, `max_pages` acotado en el
  poll y sin tope en el backfill), leyendo el id del nodo, `createdAt`,
  `actor { login }`, `previousStatus`, `status` y `project { id title }`. Esos
  eventos son exactos (hora y actor) para el campo `Status` cuando GitHub los
  registra (cambios de Status recientes y antiguos de issues y pull requests
  vuelven desde la API real; el timeline REST de issues no los devuelve). Una
  lectura GraphQL fallida (`None`) no descarta
  `closed`/`reopened`: se loguea y `status_fetched_at` queda en `NULL` para que
  el backfill siguiente reintente el elemento. Cuando los dos caminos reportan
  la misma transición de Status (mismo campo, valores y segundo), se conserva
  el evento de GraphQL y se descarta el de REST.
- **Diff de poll de los campos de opción del tablero (`source = "diff"`)**:
  cada `upsert_project_items` compara los valores `single_select` e
  `iteration` guardados de cada tarjeta con la lectura nueva antes de
  reemplazarlos y emite un evento `status_changed` por cada valor cambiado
  (`old_value`, `new_value`, `project_id`, `actor = NULL`, id determinístico
  `diff:<sha1>`). `occurred_at` es la **hora del poll** (cota superior de
  cuándo ocurrió el cambio) y la primera lectura de una tarjeta no emite nada.
  Sólo los emite la copia hogar del proyecto (el `repo_id` vinculado menor); se
  atribuyen al `content_repo` de la tarjeta cuando ese repo está registrado (si
  no, se omiten, nunca se atribuyen mal al repo del tablero). Un evento
  equivalente ya guardado dentro de una hora (otra copia o un evento de
  timeline/GraphQL) no se duplica, y un evento de estado de timeline o GraphQL
  reemplaza al diff equivalente. Este camino captura los cambios de campos de
  opción que GitHub no emite como eventos del timeline (otros campos
  single-select/iteration, o cualquier cambio de Status ausente del timeline),
  con precisión de hora de poll y sin actor.

El poll de issues lee el timeline y el historial de estados por GraphQL de
elementos nuevos o actualizados (tope de 20 por poll). Además lee primero
cualquier elemento pendiente con **movimiento en Projects** capturado como diff
de poll (`list_project_moved_missing_events`) — incluso con `304`, porque mover
una tarjeta en Projects no cambia el `updated_at` de la issue — para que un
cambio de columna en la ventana del informe tenga su historial exacto de
GraphQL en vez de sólo un diff de hora de poll (o nada). Los elementos viejos
ya cacheados se completan con:

```bash
mool repo backfill-issue-events [PATH | --all-registered] \
    [--missing | --all] [--limit N] [--pause SECONDS]
```

`--missing` (por defecto) pide elementos sin marca de sync **o** con marca
`synced` cuyo `status_fetched_at` de la migración 12 es `NULL`, primero los
que tienen un evento diff de Projects y luego los más nuevos. `--all` relee
todos los elementos cacheados (salvo `gone`), primero los leídos hace más
tiempo, así las corridas rotan sobre todo el caché. `--limit` limita la
cantidad de elementos por corrida entre repos (100 por defecto) y `--pause`
duerme entre elementos para dosificar las llamadas a la API. Es reanudable y
sale con código distinto de cero si falla algún elemento o un chequeo de
acceso al repo. Antes de marcar elementos como `gone` chequea el repo una vez
por corrida (`GET /repos/{owner}/{repo}`): un 403/404 deja todo pendiente, se
reporta una vez para ese repo y no hace fallar la corrida (exit 0 si no falló
nada más); cualquier otro fallo del chequeo del repo (p. ej. 500) se reporta
como repo fallido y sale 1. Un 404/410 de un elemento de un repo legible lo
marca `gone` con motivo `not_found`: no se pide más y no hace fallar la
corrida; 403/429 se tratan como transitorios (sin marca) y quedan pendientes
para reintentar después. Cuando el repo vuelve a responder, las filas `gone`
reintentables (`access` o una fila vieja sin motivo) se resetean y se vuelven
a leer. Después de una actualización, volvé a correr el backfill para completar
el historial de estados por GraphQL de los elementos cuyo timeline REST ya
estaba marcado antes de la migración 12. `GitStore.get_issue_events` lee la
historia y `list_issues_missing_events` lista los pendientes (con movimiento en
Projects primero).

**Alcance del historial.** Sólo los elementos cuyo historial fue leído llevan
`status_fetched_at`; el resto conserva los eventos de timeline REST o diff que
se hayan observado (los elementos nuevos/actualizados y las tarjetas movidas
los lee el poll normal; el resto del backlog se completa con el backfill de
arriba). `activity.v1` documenta esto por evento en `source` y exporta un
`event_key` estable entre fuentes junto a `event_id`: los `closed`/`reopened`
de REST conservan el id numérico REST de GitHub en `event_id` mientras que los
`status_changed` de GraphQL conservan el id de nodo GraphQL (`PVTE_…`);
`event_key` es `k:<sha1>` sobre los campos canónicos, así dos fuentes
emparejan el mismo evento sin cambiar `event_id`.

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
| `get_github_projects` | `github_projects`, `github_project_items`, `github_project_item_fields` | `repo`, `project_id`, `owner`, `number`; tarjetas con `fields` tipados (`single_select`, `iteration`, `date`, `number`, `text`) y `content_repo`; tarjetas paginadas (`limit` 1–500, `offset`) con `total`, `total_projects`, `returned`, `has_more`, `next_offset` |
| `get_github_references` | `github_references` | `repo` fuente, destino `target_repo` / `target_number` / `target_code`, más `ref_type`, `source_number`, `source_field`; paginada igual |
| `get_github_issue_events` | `github_issue_events` | `repo`, `issue_number`, rango de días locales `since`/`until` (YYYY-MM-DD en la zona `[user] timezone`), `event_type`; más antiguos primero dentro de cada repo/issue, `occurred_at` en UTC `…Z`, más `project_id` y `source`; paginado |
| `get_activity` | el documento `activity.v1` | los mismos filtros que `mool activity export` (`since`, `until`, lista `repo`, `allow_incomplete`, `reference_sources`), con la misma salida |

Las cuatro devuelven un dict y traen `stale_server` / `freshness` como las
herramientas MCP de GitHub existentes. Con `hide_project_names`, los labels
visibles de repo/org/tablero (y los destinos de cierre en `activity.v1`) se
enmascaran con `masked_label`; no se agrega desglose por persona
(`[team] per_contributor` sigue rigiendo `get_portfolio_production`). `mool
activity export` aplica el mismo enmascarado de labels cuando
`hide_project_names` está activo; la bandera enmascara labels, no texto libre
(títulos de issues/tarjetas, valores de campos `text`) ni campos de persona
(`author`, `assignees`, `actor`), que se exportan tal como están guardados,
igual que las herramientas MCP existentes. Una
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

**Guarda de privacidad.** Con `hide_project_names` activo no se agrega ninguna
fila nueva sólo con GitHub: la vista devuelve exactamente las filas que ya
mostraba la 1.39.1 — repos remote-only con actividad de GitHub en la ventana,
labels enmascarados, con la forma anterior (sin
`sessions_measurable`/`sessions_basis`) — y omite las filas del cambio 9.

## 7. Cuota REST y modo sin cosecha

Todo pedido REST recurrente del daemon va a `/repos/{owner}/{repo}/...`; el
listado `orgs/*` (o `users/*`) sólo lo llama `mool repo add --owner`
(`GitHubClient.list_owner_repos`, una vez, paginado de 100), nunca un daemon.
`/rate_limit` no gasta cuota; GraphQL (PR stats, jerarquía, historial de
estados, Projects v2) usa su propio cupo de 5.000 puntos/hora.

Para el escenario medido (53 repos, 5 dueños), antes de este arreglo (v1.39.0
y la punta de la rama previa):

| Pedido | Cadencia por repo | ETag | Gastado antes | Gastado después |
|---|---|---|---|---|
| `GET /repos/{o}/{r}/milestones` | 60 s (53/min) | no → sí | 3.180/h | ~0 (304; 200 sólo si cambia un milestone) |
| `GET /repos/{o}/{r}/issues`, página 1 | 15 s → 60 s | sí | 12.720 condicionales/h a 15 s; 304 gratis, 200 sólo si cambió | 3.180 condicionales/h a 60 s; gasta sólo si cambió |
| `/issues`, páginas 2..N | en un poll con cambios | no | hasta 57 páginas extra por oleada de cambios (13 repos con >100 ítems) | 0 en oleadas normales: corta al llegar a ítems más viejos que el tope anterior |
| `/issues/comments` | sólo en un poll de issues con cambios | pág. 1 sí; págs. 2..N cortan en el tope conocido | 304 gratis en pág. 1; cada poll con cambios releía todas las páginas de un repo con >100 comentarios | pág. 1 304 gratis; págs. 2..N cortan en el tope anterior como issues (0 en oleadas normales) |
| `/issues/{n}/timeline` | por elemento nuevo/actualizado (≤20/poll) | no | 1+ pedidos gastados por elemento actualizado | igual; menos duplicados con polls de 60 s |
| `GET /repos/{o}/{r}` (identidad) | 6 h | sí | ~9/h, 304 gratis | igual |
| `GET /repos/{o}/{r}/commits` (opt-in) | 60 s, sólo repos remotos | sí | 0 por defecto (304 gratis) | igual |
| `GET /orgs/{owner}/repos` | `mool repo add --owner` | no | 0 recurrente | igual |

Los ~70 REST/min (~4.200/h) medidos del token compartido se descomponen en
53/min (3.180/h) de polls de milestones incondicionales por daemon de 53
repos. Los ~17/min restantes coinciden con un ingestor local aparte que
comparte el token en la máquina medida (16,7/min), más las páginas de issues,
comentarios y timelines con cambios. El ETag de issues realmente devuelve 304:
si no, se verían 53 × 4 = 212 polls/min. Después del arreglo la base
determinística gastada de un daemon es 0/h (milestones e identidad son
condicionales y `orgs` no aparece); sólo gastan los cambios, y la cadencia de
60 s más el corte de paginación lo mantienen bien debajo de la meta de 1.000
REST/h. Los 304 condicionales (unos 6.360/h entre issues y milestones a 60 s)
no consumen cuota.

Los ETags (`_etags`, con clave `owner/repo/{issues,comments,milestones}`) y los
mapas de tope conocido viven en memoria del harvester: no sobreviven a un
reinicio del daemon. El primer poll tras un reinicio es un `200` que gasta por
repo (página 1 de issues más hasta 10 páginas por repo, milestones, identidad,
comentarios): un gasto único de unos pocos cientos de pedidos en la copia
medida de 53 repos (110 páginas de issues), no un costo por hora; los polls
siguientes vuelven a `304`.
Otros endpoints REST sin ETag: `GET /issues/{n}/timeline` (por elemento
nuevo/actualizado, 1+ páginas, tope 20 elementos/poll/repo), páginas 2..N de
issues/comments cuando cambiaron más de 100 elementos en una ventana (el tope
conocido no se dispara), el chequeo de acceso `GET /repos/{o}/{r}` tras un
timeline 404/410, y páginas 2..N de remote commits (opt-in). PR stats,
jerarquía, historial de estados y Projects v2 son GraphQL (cupo aparte de
5.000 puntos/hora); los owner tokens sólo eligen el token por dueño y no suman
pedidos.

```toml
[github]
issues_interval_seconds = 60        # 60 por defecto (antes 15)
milestones_interval_seconds = 60    # 60 por defecto
min_remaining = 0                   # 0 = nunca pausa (por defecto)
[daemon]
no_harvest = false                  # true = sólo sirve pantallas/API guardadas
```

- `[github] min_remaining` (`GitHubClient(min_remaining=...)`): cuando una
  respuesta REST informa `x-ratelimit-remaining` por debajo del piso, el
  siguiente pedido REST duerme hasta `x-ratelimit-reset` (+1 s), una vez por
  ventana, con una línea de log que nunca incluye el token. GraphQL es otro
  cupo y no lo frena el piso REST. `0` es el comportamiento actual.
- `--no-harvest` en `mool dashboard`, `mool daemon start` y `mool daemon
  restart`, o `MOOLMESH_NO_HARVEST=1` (gana sobre `[daemon] no_harvest`): sin
  watchers de proveedores, harvesters de Git/GitHub, observador/atribuidor de
  workspace ni cosecha de tmux; el servidor HTTP sigue sirviendo todas las
  pantallas y la API desde las bases existentes. `/health` queda `healthy`,
  lista `watchers: {}` e informa `"mode": "no-harvest"` (`"mode": "harvest"`
  si no). Un daemon de prueba o vista previa en otro puerto puede compartir
  los datos sin gastar cuota de GitHub.

## Compatibilidad

- Las opciones de coordinación que gastan cuota o disco extra están **apagadas
  por defecto** (`[github] board_fields`, `status_history`, `references`;
  `remote_commits` también). Con los defaults el daemon mantiene la lectura
  lite de Projects de 1.39.1 y pide a GitHub lo mismo o menos que en 1.39.1;
  prender cualquier opción es una acción explícita del usuario.
- Con `hide_project_names` activo, la vista de producción no agrega filas sólo
  con GitHub del cambio 9: devuelve las mismas filas que la 1.39.1 (repos
  remote-only con actividad en la ventana, labels enmascarados, misma forma);
  una lectura sobre un `workspace.db` vacío no crea su esquema.
- `mool snapshot export` / `snapshot.v1` no cambia: misma versión de esquema
  (`1.0`), mismos campos, mismos bytes para los mismos datos. Las tablas nuevas
  y las columnas de las migraciones 10, 11, 12 y 13 no se leen allí y ninguna
  columna existente cambia.
- `activity.v1` es `1.1`: campos opcionales nuevos (`board[].content_repo`,
  `events[].project_id`/`project`/`source`/`event_key`,
  `freshness.boards`), tarjetas únicas en todo el documento por
  `(project_id, item_id)` con todas las tarjetas de los tableros exportados
  (sin filtro por `content_number`), `content_number` nullable para borradores
  y el filtro opcional `--reference-sources` (`get_activity` acepta la misma
  lista). Los campos de `1.0` conservan nombre y forma; `snapshot.v1` sigue en
  `1.0` e idéntico byte a byte.
- Las migraciones 12 y 13 son aditivas; una `github.db` en migraciones 9-11
  todavía exporta (campos nuevos vacíos/`timeline`) sin migrarse.
- Los endpoints del dashboard y las herramientas MCP conservan sus formas; las herramientas MCP nuevas y los campos `sessions_measurable`/`sessions_basis` en las filas de producción sólo con GitHub son aditivos.
- `mool-ops` no se ve afectado (sólo consume los exports de snapshot y
  effort).
- Las tablas nuevas caen en cascada al quitar un repo (`mool repo remove`),
  como los datos de repo ya existentes.
