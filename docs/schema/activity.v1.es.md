# Exportación de actividad — esquema `activity.v1` (`moolmesh.activity`)

`mool activity export` escribe un JSON determinístico con los datos de
coordinación cacheados en `github.db`: issues y pull requests activos en un
rango de días locales, sus campos de tablero Projects v2, las referencias
extraídas de su texto y de la API, y su historial de estados del timeline. Es
el compañero por elemento de [`snapshot.v1`](snapshot.v1.md):

- `snapshot.v1` sigue siendo el contrato de **conteos** por período y stats de
  PRs mergeadas (mool-ops lo consume; no cambia);
- `activity.v1` agrega los **elementos, campos de tablero, enlaces y cambios
  de estado** que necesita el centinela para dirección, flujo y quién trabaja
  en qué;
- `mool-ops.activity` (en el repo externo mool-ops) es otro archivo con
  conteos por día local; este esquema no lo reemplaza ni lo contradice.

Versión del contrato: `schema_version` `"1.0"` (`schema: "activity.v1"`,
`kind: "moolmesh.activity"`). Un campo opcional nuevo sube la minor; un borrado
o renombre la major.

```
mool activity export --since AAAA-MM-DD --until AAAA-MM-DD \
    [--repo OWNER/NAME ...] [--output ARCHIVO] [--allow-incomplete]
```

Sólo lectura: `github.db` se abre `mode=ro`; no hay llamadas a la API de
GitHub ni migración. Sobre un `github.db` anterior a las migraciones de
coordinación el export funciona igual sin migrarlo: las tarjetas viejas del
tablero salen con `project_id: ""` y `fields: []`, y `references` y `events`
vienen vacíos. Los repos de `exclude_owners` / `exclude_repos` responden igual
que uno no registrado.

## Ejemplo (ficticio)

```json
{
  "schema": "activity.v1",
  "schema_version": "1.0",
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
        {"item_number": 10, "event_id": "12345", "event_type": "status_changed",
         "field": "Estado", "old_value": "In progress", "new_value": "In review",
         "actor": "alice", "occurred_at": "2026-11-02T15:00:00Z"}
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
| `schema_version` | string | `"1.0"`; sigue la regla de versión de arriba. |
| `kind` | string | Siempre `"moolmesh.activity"` (distinto de `mool-ops.activity`). |
| `timezone` | string | Zona que define los días locales: `[user] timezone`, `"UTC"` o la zona del sistema nombrada, misma regla que `snapshot.v1`. |
| `period` | object | `start`, `end` (días locales, inclusivos), `days`. |
| `repos` | array | Repositorios del export, ordenados por id numérico de GitHub y luego label. Con `--repo` repetido, sólo esos; sin él, todos los registrados salvo `exclude_owners`/`exclude_repos`. |

## Objeto por repo

| Campo | Tipo | Significado |
|---|---|---|
| `repo` | object | `id` (id numérico de GitHub o `null`), `label` (`owner/name`), `kind` (`code` o `board`; un repo remoto sin clon es `code`). |
| `org` | string | Alias de cliente del dueño (`client_owner_aliases` / registro), si no el dueño, misma regla que `org` de `snapshot.v1`. |
| `freshness` | object | `complete: true` cuando el último sync exitoso de GitHub del repo ocurrió después del fin de `until`; si no `complete: false` más `last_github_sync_at` (UTC o `null`) y una nota. Sin `--allow-incomplete` un repo incompleto se rechaza (exit 3). |
| `elements` | array | Issues y PRs activos en el período, ordenados por `number`. |
| `board` | array | Tarjetas actuales de Projects v2 de esos elementos (cambio 1), ordenadas por `(project_id, item_id)`. |
| `references` | array | Referencias cuyo `source_number` es un elemento de este export (cambio 2), ordenadas por la tupla de abajo. |
| `events` | array | Historial de estados del timeline de los elementos exportados (cambio 3), primero los más viejos por `(item_number, occurred_at, event_id)`. |
| `notes` | array de strings | Notas automáticas (p. ej. un período incompleto permitido con `--allow-incomplete`). |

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

### `board[]` (cambio 1)

Sólo se incluyen las tarjetas cuyo `content_number` es el número de un elemento
exportado. Los campos se ordenan por `name`; cada campo conserva su tipo:

| Campo | Tipo | Significado |
|---|---|---|
| `item_id`, `project_id`, `project` | string | Id de tarjeta, id de Project v2 y título. |
| `content_type` | string | `Issue`, `PullRequest` o `DraftIssue` según lo guardado. |
| `content_number` | integer | Número de issue/PR (une con `elements[].number`). |
| `title`, `status` | string / string o null | Título de la tarjeta y su valor de `Status` (si existe). |
| `fields` | array | Cada `{name, type}` más `value`, `date`, `number`, `detail` opcionales: `type` es `single_select`, `iteration`, `date`, `number` o `text`; `date` lleva la fecha ISO de los campos `date` (también en `value`), `number` el valor numérico de los campos `number`, `detail` los metadatos de iteración (`iteration_id`, `start_date`, `duration`) cuando existen. |

### `references[]` (cambio 2)

| Campo | Tipo | Significado |
|---|---|---|
| `source_number` | integer | Elemento donde aparece la referencia. |
| `source_field` | string | `title`, `body`, `comment` o `api` (padre/sub-issue desde la API). |
| `source_id` | string | Id del comentario para `comment`; vacío en el resto. |
| `ref_type` | string | `issue` (`#n`), `cross_repo` (`owner/repo#n`), `url` (URL de issue/PR), `closing` (palabra de cierre), `external` (`reference_patterns` configurado), `sub_issue` o `parent`. |
| `target_repo` | string | `owner/repo` calificado; en referencias relativas es el repo fuente; vacío en códigos externos. |
| `target_number` | integer | Número destino de issue/PR; `0` en códigos externos. |
| `target_code` | string | Código externo encontrado; vacío en el resto. |

### `events[]` (cambio 3)

| Campo | Tipo | Significado |
|---|---|---|
| `item_number` | integer | Número del elemento. |
| `event_id` | string | Id del evento de GitHub o `h:<sha1>` determinístico. |
| `event_type` | string | `closed`, `reopened` o `status_changed`. |
| `field` | string | Nombre del campo de Project para `status_changed` (normalmente `Status`); vacío para closed/reopened. |
| `old_value`, `new_value` | string o `null` | Valor anterior/nuevo (`open`→`closed`, `closed`→`open`, o los valores de estado/columna de Project que dé GitHub). |
| `actor` | string o `null` | Login de GitHub. |
| `occurred_at` | string | UTC `AAAA-MM-DDTHH:MM:SSZ`. |

## Determinismo

Dos exports con los mismos argumentos `--since`/`--until`/`--repo` sobre el
mismo `github.db` dan texto idéntico byte a byte: cada array tiene un orden
fijo, `json.dumps(..., sort_keys=True, indent=2, ensure_ascii=False)` más un
salto de línea final, y no hay hora de generación. Un repo con
`freshness.complete = false` (`--allow-incomplete`) incluye su último sync y
por eso no es reproducible por naturaleza, igual que un `snapshot.v1`
incompleto.

## Códigos de salida

| Exit | Significado |
|---|---|
| `0` | OK (stdout o `--output` atómico). |
| `1` | Repo no registrado/excluido, sin `github.db` o sin repos para exportar. |
| `2` | Argumentos inválidos (`--since`/`--until` no son fechas, `since > until`, repo mal formado). |
| `3` | El período no está cubierto por el último sync de GitHub de algún repo pedido; pasá `--allow-incomplete` para exportarlo marcado `freshness.complete = false`. |

## JSON Schema

Esquema legible por máquina: [`activity.v1.schema.json`](activity.v1.schema.json).
