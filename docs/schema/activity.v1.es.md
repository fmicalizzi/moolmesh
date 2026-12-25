# Exportación de actividad — esquema `activity.v1` (`moolmesh.activity`)

`mool activity export` escribe un JSON determinístico con los datos de
coordinación cacheados en `github.db`: issues y pull requests activos en un
rango de días locales, sus campos de tablero Projects v2, las referencias
extraídas de su texto y de la API, y su historial de estados (timeline REST,
historial de estados de Projects por GraphQL y diffs de campos de opción del
tablero). Es el compañero por elemento de [`snapshot.v1`](snapshot.v1.md):

- `snapshot.v1` sigue siendo el contrato de **conteos** por período y stats de
  PRs mergeadas (mool-ops lo consume; no cambia);
- `activity.v1` agrega los **elementos, campos de tablero, enlaces y cambios
  de estado** que necesita el centinela para dirección, flujo y quién trabaja
  en qué;
- `mool-ops.activity` (en el repo externo mool-ops) es otro archivo con
  conteos por día local; este esquema no lo reemplaza ni lo contradice.

Versión del contrato: `schema_version` `"1.1"` (`schema: "activity.v1"`,
`kind: "moolmesh.activity"`). Un campo opcional nuevo sube la minor; un borrado
o renombre la major. `1.1` es aditiva sobre `1.0`: las tarjetas del tablero
suman `content_repo` y son únicas en todo el documento por `(project_id,
item_id)` (todas las tarjetas de los tableros exportados, sin filtro por
`content_number`; `content_number` es `null` en un DraftIssue); los eventos
suman `project_id`, `project`, `source` y el opcional estable `event_key`; la
`freshness` suma el objeto opcional `boards` cuando falló la lectura de un
tablero; y `--reference-sources` filtra los orígenes de las referencias. Las
claves, formas y semánticas existentes de `elements` y de las referencias no
cambian.

```
mool activity export --since AAAA-MM-DD --until AAAA-MM-DD \
    [--repo OWNER/NAME ...] [--reference-sources ORÍGENES] \
    [--output ARCHIVO] [--allow-incomplete]
```

`--reference-sources` es una lista opcional separada por comas de orígenes de
referencia (`title`, `body`, `comment`, `api`); sin ella van todos (el
comportamiento de `1.0`). Un origen desconocido es argumento inválido (exit 2).

Sólo lectura: `github.db` se abre `mode=ro`; no hay llamadas a la API de
GitHub ni migración. Sobre un `github.db` anterior a las migraciones de
coordinación el export funciona igual sin migrarlo: las tarjetas viejas del
tablero salen con `project_id: ""`, `content_repo: ""` y `fields: []`, y
`references` y `events` vienen vacíos. Sobre una base entre las migraciones 11
y 12 (tablas de coordinación sin las columnas aditivas nuevas) `content_repo`
es `""` y los eventos viejos salen con `project_id: ""`, `project: ""` y
`source: "timeline"`. Los repos de `exclude_owners` / `exclude_repos`
responden igual que uno no registrado.

## Ejemplo (ficticio)

```json
{
  "schema": "activity.v1",
  "schema_version": "1.1",
  "kind": "moolmesh.activity",
  "timezone": "America/Costa_Rica",
  "period": {"start": "2026-11-02", "end": "2026-11-03", "days": 2},
  "repos": [
    {
      "repo": {"id": 1001, "label": "acme-dev/portal", "kind": "code"},
      "org": "acme",
      "freshness": {"complete": true},
      "elements": [
        {
          "number": 10,
          "type": "pull_request",
          "title": "fix(cart): keep coupon after refresh",
          "state": "closed",
          "author": "alice",
          "assignees": ["bob"],
          "labels": ["bug"],
          "milestone": {"number": 3, "title": "R3", "state": "open",
                        "due_on": "2026-11-30T00:00:00Z"},
          "created_at": "2026-10-30T12:00:00Z",
          "updated_at": "2026-11-02T17:00:00Z",
          "closed_at": "2026-11-02T17:00:00Z",
          "pr": {
            "state": "merged",
            "merged_at": "2026-11-02T17:00:00Z",
            "additions": 340,
            "deletions": 80,
            "files_changed": 9,
            "closes": ["acme-dev/portal#5"]
          }
        }
      ],
      "board": [
        {
          "item_id": "PVTI_item1",
          "project_id": "PVT_board",
          "project": "Acme Roadmap",
          "content_type": "PullRequest",
          "content_number": 10,
          "content_repo": "acme-dev/portal",
          "title": "fix(cart): keep coupon after refresh",
          "status": "In review",
          "fields": [
            {"name": "Estado", "type": "single_select", "value": "In review"},
            {"name": "Fecha", "type": "date", "value": "2026-11-05",
             "date": "2026-11-05"},
            {"name": "Puntos", "type": "number", "value": "3", "number": 3.0},
            {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
             "detail": {"iteration_id": "it1", "start_date": "2026-11-02",
                        "duration": 14}}
          ]
        }
      ],
      "references": [
        {"source_number": 10, "source_field": "body", "source_id": "",
         "ref_type": "closing", "target_repo": "acme-dev/portal",
         "target_number": 5, "target_code": ""}
      ],
      "events": [
        {"item_number": 10, "event_id": "PVTE_12345",
         "event_key": "k:0123456789abcdef0123456789abcdef01234567",
         "event_type": "status_changed", "field": "Status",
         "old_value": "In progress", "new_value": "In review",
         "actor": "alice", "occurred_at": "2026-11-02T15:00:00Z",
         "project_id": "PVT_board", "project": "Acme Roadmap",
         "source": "graphql"}
      ],
      "notes": []
    }
  ]
}
```

## Campos de cabecera

| Campo | Tipo | Significado |
|---|---|---|
| `schema` | string | Siempre `"activity.v1"`. |
| `schema_version` | string | `"1.1"`; sigue la regla de versión de arriba. |
| `kind` | string | Siempre `"moolmesh.activity"` (distinto de `mool-ops.activity`). |
| `timezone` | string | Zona que define los días locales: `[user] timezone`, `"UTC"` o la zona del sistema nombrada, misma regla que `snapshot.v1`. |
| `period` | object | `start`, `end` (días locales, inclusivos), `days`. |
| `repos` | array | Repositorios del export, ordenados por id numérico de GitHub y luego label. Con `--repo` repetido, sólo esos; sin él, todos los registrados salvo `exclude_owners`/`exclude_repos`. |

## Objeto por repo

| Campo | Tipo | Significado |
|---|---|---|
| `repo` | object | `id` (id numérico de GitHub o `null`), `label` (`owner/name`), `kind` (`code` o `board`; un repo remoto sin clon es `code`). |
| `org` | string | Alias de cliente del dueño (`client_owner_aliases` / registro), si no el dueño, misma regla que `org` de `snapshot.v1`. |
| `freshness` | object | `complete: true` cuando el último sync exitoso de GitHub del repo ocurrió después del fin de `until`; si no `complete: false` más `last_github_sync_at` (UTC o `null`) y una nota. Sin `--allow-incomplete` un repo incompleto se rechaza (exit 3). Cuando falló la lectura de las tarjetas de un tablero, el objeto opcional `boards` (abajo) lo informa sin cambiar `complete`. |
| `elements` | array | Issues y PRs activos en el período, ordenados por `number`. |
| `board` | array | Tarjetas actuales de Projects v2 de los tableros del repo (cambio 1), únicas en todo el documento por `(project_id, item_id)`, ordenadas por `(project_id, item_id)`. |
| `references` | array | Referencias cuyo `source_number` es un elemento de este export (cambio 2), ordenadas por la tupla de abajo. |
| `events` | array | Historial de estados de los elementos exportados (cambio 3), primero los más viejos por `(item_number, occurred_at, event_id)`, con procedencia en `source`. |
| `notes` | array de strings | Notas automáticas (p. ej. un período incompleto permitido con `--allow-incomplete`). |

### `freshness.boards` (opcional, `1.1`)

Presente sólo cuando falló la lectura de uno o más tableros Projects v2 (por
ejemplo un límite de GraphQL). Las tarjetas anteriores se conservan en
`board`, se agrega la misma nota a `notes` del repo y `freshness.complete`
sigue indicando la cobertura del período: un fallo de tablero no marca todo el
repo como incompleto ni obliga a `--allow-incomplete`.

| Campo | Tipo | Significado |
|---|---|---|
| `complete` | boolean | `false` mientras alguna lectura del tablero está fallando. |
| `failed` | integer | Cantidad de tableros con fallos (filas con `read_failures > 0`). |
| `failures` | integer | Suma de los fallos consecutivos de esos tableros. |
| `items` | array | Un objeto por tablero fallido, ordenado por `project_id`: `project_id`, `project` (título), `failures` (lecturas fallidas consecutivas), `last_error` (motivo corto, p. ej. un mensaje `RATE_LIMIT` de GraphQL o `HTTP 500`), `last_failed_at` (UTC o `null`), `last_read_ok_at` (UTC o `null`), `note` (resumen legible). |

### Selección de elementos

Una issue o PR es un elemento del export cuando se cumple al menos una:

- `created_at`, `updated_at`, `closed_at` o `pr_merged_at` cae en un día local
  de `period.start..period.end`; o
- alguno de sus eventos del timeline guardados ocurrió en un día del período.

Los elementos son la fila cacheada completa, no sólo el cambio del período.

### `elements[]`

| Campo | Tipo | Significado |
|---|---|---|
| `number` | integer | Número de issue/PR. |
| `type` | string | `issue` o `pull_request`. |
| `title` | string | Título cacheado. |
| `state` | string | `open` o `closed` (como lo devolvió GitHub). |
| `author` | string | Login de GitHub (string vacío si no se conoce/borró). |
| `assignees` | array de strings | Ordenados. |
| `labels` | array de strings | Ordenados. |
| `milestone` | object o `null` | `number`, `title`, `state`, `due_on` de `github_milestones` cuando el elemento tiene milestone; title/state pueden ser `null` si la fila del milestone no está cacheada. |
| `created_at`, `updated_at`, `closed_at` | string o `null` | UTC `AAAA-MM-DDTHH:MM:SSZ`. |
| `pr` | object o `null` | Presente para `pull_request`; `null` para issues. |
| `pr.state` | string o `null` | Estado del pipeline (`draft`, `review`, `approved`, `merged`, `closed`). |
| `pr.merged_at` | string o `null` | Timestamp UTC. |
| `pr.additions`, `pr.deletions`, `pr.files_changed` | integer o `null` | Stats cacheados por PR; `null` hasta que se traen. |
| `pr.closes` | array de strings | `owner/repo#n` calificados y ordenados desde las referencias de cierre de GitHub (`github_pr_closing_refs`), misma forma que `by_pr[].closes` de `snapshot.v1`. |

### `board[]` (cambio 1, `1.1`)

Se incluye toda tarjeta guardada en los tableros de los repos exportados: las
tarjetas **no** se filtran por `content_number` contra los elementos del repo
del tablero, así que están las tarjetas cruzadas (contenido de otro repo) y
las de contenido fuera del período. Las tarjetas son **únicas en todo el
documento por `(project_id, item_id)`**: un proyecto vinculado a varios repos
se guarda en cada uno y repetiría sus tarjetas, así que el primer repo en
orden del documento conserva la tarjeta y los demás la omiten; `content_repo`
dice dónde vive el contenido. Los campos se ordenan por `name`; cada campo
conserva su tipo:

| Campo | Tipo | Significado |
|---|---|---|
| `item_id`, `project_id`, `project` | string | Id de tarjeta, id de Project v2 y título. |
| `content_type` | string | `Issue`, `PullRequest` o `DraftIssue` según lo guardado. |
| `content_number` | integer o `null` | Número de issue/PR (une con `elements[].number`); `null` en una tarjeta DraftIssue. |
| `content_repo` | string | `owner/repo` del contenido (issue/PR) de la tarjeta (`""` en un borrador o en una fila vieja cacheada antes de la migración 12). |
| `title`, `status` | string / string o null | Título de la tarjeta y su valor de `Status` (si existe). |
| `fields` | array | Cada `{name, type}` más `value`, `date`, `number`, `detail` opcionales: `type` es `single_select`, `iteration`, `date`, `number` o `text`; `date` lleva la fecha ISO de los campos `date` (también en `value`), `number` el valor numérico de los campos `number`, `detail` los metadatos de iteración (`iteration_id`, `start_date`, `duration`) cuando existen. |

### `references[]` (cambio 2)

`--reference-sources` conserva sólo las referencias cuyo `source_field` está
en la lista separada por comas (`title`, `body`, `comment`, `api`); sin él se
exportan todos los orígenes.

| Campo | Tipo | Significado |
|---|---|---|
| `source_number` | integer | Elemento donde aparece la referencia. |
| `source_field` | string | `title`, `body`, `comment` o `api` (padre/sub-issue desde la API). |
| `source_id` | string | Id del comentario para `comment`; vacío en el resto. |
| `ref_type` | string | `issue` (`#n`), `cross_repo` (`owner/repo#n`), `url` (URL de issue/PR), `closing` (palabra de cierre), `external` (`reference_patterns` configurado), `sub_issue` o `parent`. |
| `target_repo` | string | `owner/repo` calificado; en referencias relativas es el repo fuente; vacío en códigos externos. |
| `target_number` | integer | Número destino de issue/PR; `0` en códigos externos. |
| `target_code` | string | Código externo encontrado; vacío en el resto. |

### `events[]` (cambio 3, `1.1`)

| Campo | Tipo | Significado |
|---|---|---|
| `item_number` | integer | Número del elemento. |
| `event_id` | string | Id de evento propio de la fuente. Los `closed`/`reopened` del timeline REST conservan el id numérico REST de GitHub (string decimal); los eventos de estado de GraphQL conservan el id de nodo GraphQL (`PVTE_…`); un evento sintetizado sin id es `h:<sha1>` (timeline) o `g:<sha1>` (GraphQL), y un diff de poll es `diff:<sha1>`. El mismo `closed`/`reopened` leído por REST y por GraphQL tiene por eso `event_id` distinto aunque todo su contenido coincida; para emparejar entre fuentes usá `event_key`. |
| `event_key` | string (opcional, `1.1`) | Clave estable entre fuentes: `k:` + SHA-1 hex del array JSON compacto UTF-8 `[event_type, field, old_value, new_value, actor, occurred_at, project_id]` (`json.dumps(..., ensure_ascii=False, separators=(",", ":"))`; los ausentes van como `null`, los strings vacíos como `""`). Dos fuentes que observaron el mismo evento (mismo tipo, campo, valores, actor, segundo UTC y proyecto) calculan la misma clave; `event_id` no cambia. La clave está acotada a su elemento (dos elementos distintos con la misma transición en el mismo segundo producen la misma clave), así que emparejala junto con `item_number`. |
| `event_type` | string | `closed`, `reopened` o `status_changed`. |
| `field` | string | Nombre del campo de Project para `status_changed` (normalmente `Status`, o cualquier campo de opción capturado por un diff de poll); vacío para closed/reopened. |
| `old_value`, `new_value` | string o `null` | Valor anterior/nuevo (`open`→`closed`, `closed`→`open`, o los valores de opción del tablero). |
| `actor` | string o `null` | Login de GitHub; `null` en un diff de poll (GitHub no expone el actor ahí). |
| `occurred_at` | string | UTC `AAAA-MM-DDTHH:MM:SSZ`. |
| `project_id` | string | Id de nodo de Projects v2 para `status_changed`; `""` en closed/reopened o filas desconocidas/viejas. |
| `project` | string | Título de Projects v2 cuando se conoce; `""` si no. |
| `source` | string | Procedencia: `timeline` (timeline REST del issue), `graphql` (`ProjectV2ItemStatusChangedEvent` de GraphQL) o `diff` (diff de poll de los campos de opción del tablero). |

#### Precisión de cada camino del historial

- **Timeline REST (`source = "timeline"`)**: `closed`/`reopened` son exactos
  (id de evento, fecha y actor de GitHub). GitHub sólo incluye eventos de
  estado/columna de Project (`project_v2_item_status_changed`,
  `moved_columns_in_project`) cuando los registra; si vienen, se guardan con
  fecha, actor y proyecto exactos.
- **Historial de estados por GraphQL (`source = "graphql"`)**: lee
  `ProjectV2ItemStatusChangedEvent` de `timelineItems` de la issue/PR (campo
  `Status`, estado anterior/nuevo, `createdAt` exacto, actor, id/título del
  proyecto; paginado con `pageInfo`/`after`; una lectura fallida se reintenta
  en el backfill siguiente y no descarta `closed`/`reopened`). Cubre sólo el
  campo `Status`. Mientras GitHub registra esos eventos son el historial
  exacto (cambios de Status recientes y antiguos de issues y pull requests
  vuelven desde la API real; el timeline REST de issues no los devuelve).
- **Diff de poll (`source = "diff"`)**: cada poll de Projects v2 compara los
  campos `single_select` e `iteration` guardados de cada tarjeta con la
  lectura nueva y guarda un evento `status_changed` por cada valor cambiado
  (valor viejo, valor nuevo, id de proyecto, `actor = null`). La fecha es la
  del **poll**, o sea una cota superior de cuándo ocurrió el cambio; la
  primera lectura de una tarjeta no emite eventos. Sólo los emite la copia
  hogar del proyecto (el repo vinculado de menor id) y se atribuyen al
  `content_repo` de la tarjeta cuando ese repo está registrado. Un evento
  equivalente ya guardado (otra copia del repo, o un evento de
  timeline/GraphQL dentro de una hora) no se duplica, y un evento posterior de
  GraphQL/timeline reemplaza al diff de poll equivalente. Este camino captura
  los cambios de campos de opción que GitHub no emite como eventos del
  timeline (otros campos single-select/iteration, o cualquier cambio de Status
  ausente del timeline), con precisión de hora de poll y sin actor.

## Determinismo

Dos exports con los mismos argumentos `--since`/`--until`/`--repo`/`--reference-sources` sobre el
mismo `github.db` dan texto idéntico byte a byte: cada array tiene un orden
fijo, `json.dumps(..., sort_keys=True, indent=2, ensure_ascii=False)` más un
salto de línea final, y no hay hora de generación. Un repo con
`freshness.complete = false` (`--allow-incomplete`) incluye su último sync y
por eso no es reproducible por naturaleza, igual que un `snapshot.v1`
incompleto; lo mismo aplica a `freshness.boards` y su nota mientras falla la
lectura de un tablero.

## Códigos de salida

| Exit | Significado |
|---|---|
| `0` | OK (stdout o `--output` atómico). |
| `1` | Repo no registrado/excluido, sin `github.db` o sin repos para exportar. |
| `2` | Argumentos inválidos (`--since`/`--until` no son fechas, `since > until`, repo mal formado, origen de referencia desconocido). |
| `3` | El período no está cubierto por el último sync de GitHub de algún repo pedido; pasá `--allow-incomplete` para exportarlo marcado `freshness.complete = false`. |

## JSON Schema

Esquema legible por máquina: [`activity.v1.schema.json`](activity.v1.schema.json).
