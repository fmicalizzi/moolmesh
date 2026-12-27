# Export de digests — `mool digest export` (`moolmesh.digest.v1`)

`mool digest export` escribe los digests diarios o semanales **ya guardados**
en `daily_digests` (`~/.moolmesh/github.db`) a una carpeta con archivos Markdown
y JSON, un par por repo y período. Es un export de sólo lectura: **nunca llama
al LLM** y nunca genera un digest. Un digest que no se guardó antes no se
exporta.

```
mool digest export --since S [--until U] [--period daily|weekly] \
    [--repo R] --dir DIR [--min-level 3]
```

| Opción | Significado |
|---|---|
| `--since S` | Inicio del rango. Mismos formatos que `mool digest backfill`: `Nd`, `Nw` o `AAAA-MM-DD`. Los valores relativos cuentan hacia atrás desde hoy (`60d` = hace 60 días); el fin por defecto es ayer (día local). Una fecha fija de hoy o posterior se rechaza (`--since` debe dejar lugar hasta ayer, la regla del backfill), incluso si se pasa un `--until` explícito posterior. |
| `--until U` | Fin inclusivo opcional del rango, con los mismos formatos (`Nd`, `Nw` o `AAAA-MM-DD`; los relativos cuentan hacia atrás desde hoy). Por defecto: ayer. |
| `--period daily\|weekly` | Período del digest (por defecto `daily`). Los rangos semanales cubren sólo semanas completas de lunes a domingo, como `digest backfill`; la fecha del archivo es el lunes (`week_start`). |
| `--repo R` | Sólo ese repo (`OWNER/REPO`, nombre del repo o ruta registrada); por defecto: todos los repos registrados. |
| `--dir DIR` | Directorio de salida obligatorio. |
| `--min-level N` | Nivel mínimo de digest a exportar: `1`, `2` o `3` (por defecto `3`). Para cada período se exporta el nivel guardado más alto que cumpla el mínimo: L3 si existe; si no, L2, y así. Los períodos cuyo mejor nivel guardado queda por debajo del mínimo se cuentan como `salteados por nivel`. |

## Estructura de salida

```
DIR/<slug-del-repo>/<period>-<fecha>.json
DIR/<slug-del-repo>/<period>-<fecha>.md
```

- `<period>` es `daily` o `weekly`; `<fecha>` es `AAAA-MM-DD` (en el semanal es
  el lunes de la semana, `week_start`).
- `<slug-del-repo>` es un slug seguro para el sistema de archivos derivado de
  la etiqueta del repo: la `/` que une owner y repo pasa a `__` y cada segmento
  se sanea por separado (los caracteres fuera de `A-Z`, `a-z`, `0-9`, `.`, `_` y
  `-` pasan a `-`, las secuencias de puntos se colapsan y se recortan los
  extremos). `acme/widget` queda `acme__widget`; como el separador se conserva,
  las etiquetas que sólo difieren en dónde cae la barra no colisionan
  (`a-b/c` es `a-b__c` y `a/b-c` es `a__b-c`).
- Con `[workspace] hide_project_names = true`, la etiqueta se enmascara primero
  con `masked_label` y el slug se deriva de **esa** etiqueta enmascarada: el
  owner/repo real nunca aparece en el nombre del directorio ni en los archivos.
  Por ejemplo `masked_label("acme/widget", true)` es `hidden:<16 hex>`, cuyo
  slug queda `hidden-<16 hex>` (los dos puntos no son seguros para sistemas de
  archivos).

El documento JSON es UTF-8 canónico, con claves ordenadas, indentación de 2
espacios y salto de línea final. El archivo Markdown lleva un front matter YAML
con los mismos campos clave y después la narrativa.

## Esquema `moolmesh.digest.v1`

JSON Schema legible por máquina:
[`docs/schema/digest.v1.schema.json`](schema/digest.v1.schema.json).

| Campo | Tipo | Significado |
|---|---|---|
| `schema` | string | Siempre `"moolmesh.digest.v1"`. |
| `repo` | string | Etiqueta del repo (`owner/name`); `masked_label(repo, true)` bajo `hide_project_names`. Nunca el nombre real cuando el enmascarado está activo. |
| `period` | string | `"daily"` o `"weekly"`. |
| `date` | date | Sólo diario: día local (`AAAA-MM-DD`). |
| `week_start` | date | Sólo semanal: lunes de la semana (`AAAA-MM-DD`). |
| `level` | integer | Nivel del digest exportado (`1`, `2` o `3`). |
| `narrative` | string | La narrativa L3 si existe; si no, el texto L2 del digest (`text`). |
| `figures` | object | Cifras L1 del `stats` guardado en el digest: `commits`, `lines_added`, `lines_removed`, `authors` (cantidad), `prs_merged`, `prs_opened`, `issues_closed`, `issues_opened`. Enteros no negativos. |
| `generated_at` | string | Cuándo se guardó el digest (`daily_digests.created_at`, o el `generated_at` del digest si lo trae). |
| `exported_at` | string | Hora UTC de este export (`AAAA-MM-DDTHH:MM:SSZ`). |
| `moolmesh_version` | string | Versión de MoolMesh que hizo el export. |

Ejemplo (ficticio):

```json
{
  "date": "2026-04-15",
  "exported_at": "2026-04-20T10:00:00Z",
  "figures": {
    "authors": 1,
    "commits": 2,
    "issues_closed": 1,
    "issues_opened": 1,
    "lines_added": 12,
    "lines_removed": 3,
    "prs_merged": 1,
    "prs_opened": 1
  },
  "generated_at": "2026-04-16T02:10:00+00:00",
  "level": 3,
  "moolmesh_version": "1.41.0",
  "narrative": "El repo acme/widget cerró 1 PR y 1 issue; se tocaron 2 commits en src/app.py.",
  "period": "daily",
  "repo": "acme/widget",
  "schema": "moolmesh.digest.v1"
}
```

El Markdown que lo acompaña:

```markdown
---
schema: "moolmesh.digest.v1"
repo: "acme/widget"
period: "daily"
date: "2026-04-15"
level: 3
figures:
  authors: 1
  commits: 2
  issues_closed: 1
  issues_opened: 1
  lines_added: 12
  lines_removed: 3
  prs_merged: 1
  prs_opened: 1
generated_at: "2026-04-16T02:10:00+00:00"
exported_at: "2026-04-20T10:00:00Z"
moolmesh_version: "1.41.0"
---

El repo acme/widget cerró 1 PR y 1 issue; se tocaron 2 commits en src/app.py.
```

## Enmascarado (`hide_project_names`)

Con `[workspace] hide_project_names = true`:

- `repo` es `masked_label(owner/name, true)` y el slug del directorio se deriva
  de esa etiqueta enmascarada.
- `narrative` pasa por `hub.digests.privacy.mask_repo_text`: las apariciones
  de la etiqueta completa del repo, del owner y del nombre del repo se
  reemplazan por `masked_label` (sin distinguir mayúsculas; los límites de
  token tratan `/`, `-`, `_` y la puntuación como separadores), cubriendo
  branches, paths, títulos de PR/issue y nombres de autores que los contengan.
  `figures` lleva sólo los ocho conteos L1 (enteros no negativos), así que no
  contiene nombres.
- Esto también se aplica a un digest que se **guardó** con nombres reales (por
  ejemplo generado por el proveedor local con `hide_project_names` apagado): el
  export lo enmascara al salir.

Igual que en los prompts de digests, los nombres camelCase pegados
(`acmeWidget`, `WidgetHelper`) y los nombres con una letra o un dígito pegados
(`widget2`) no los enmascara `mask_repo_text`.

## Escritura: atómica, idempotente, privada

- **Atómica:** cada archivo se escribe en un `.tmp` en el mismo directorio, se
  sincroniza con `fsync` y se mueve con `os.replace`.
- **Idempotente por hash de contenido:** el hash excluye el volátil
  `exported_at`. Si el payload y el Markdown renderizado son idénticos a lo que
  ya está en disco, los archivos **no se reescriben** y su mtime no cambia. Si
  el contenido cambió (por ejemplo apareció un L3 donde se exportaba un L2), se
  reemplazan ambos.
- **Par coherente:** el `.md` y el `.json` de un digest siempre comparten el
  mismo `exported_at`. Cuando falta un lado o está dañado y el otro todavía
  coincide con el contenido, sólo se escribe el lado faltante y reutiliza el
  `exported_at` del lado existente (el archivo existente no se toca). Un par
  preexistente cuyos dos `exported_at` difieren se reconcilia igual en la
  próxima corrida, conservando el valor del JSON.
- **Informe:** la línea final imprime los contadores: `escritos`,
  `sin cambios` y `salteados por nivel` (salteados porque el nivel guardado
  quedó por debajo de `--min-level`), más el total. Las líneas por entrada
  nombran la etiqueta del repo (enmascarada bajo `hide_project_names`), la
  fecha, el período y la acción; no se imprimen rutas absolutas.
- **Permisos:** los directorios creados por el export quedan `0700` y los
  archivos `0600` (se fijan explícitamente, sin depender del `umask`). Los
  directorios padre preexistentes conservan su modo.
- **Sin datos del host:** los archivos exportados no contienen rutas absolutas,
  ni nombre de máquina, ni ruta de la base. No pases rutas absolutas en los
  datos del digest.

Código de salida `0` si todo va bien; `2` para argumentos inválidos, un
`--repo` desconocido o un `github.db` inexistente.
