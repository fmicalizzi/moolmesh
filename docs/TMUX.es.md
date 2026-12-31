# El observador de tmux, explicado

English: [TMUX.md](TMUX.md)
Hoja de decisiones: [TMUX-decisions.es.md](TMUX-decisions.es.md)

Este documento cuenta qué hace el observador de tmux de MoolMesh, con las reglas y números tal como están en el código. Está pensado para leerlo sin ser programador de este código.

## 1. En una frase

MoolMesh mira los panes de tmux de esta máquina y de hosts remotos por SSH, calcula para cada pane dos ejes —actividad y atención— y de ahí su color (el semáforo de dos ejes) y, si hay un servidor de LLM configurado, le pide una frase corta en español; guarda la foto actual y un historial en `~/.moolmesh/tmux.db`.

Lo que **no** hace: el observador nunca escribe en tmux. Sólo lee de tmux con `list-panes`, `list-clients` y `capture-pane`; no manda teclas, no crea ni mata sesiones, ventanas o panes. La única excepción es el comando explícito `mool tmux demo` (sección 11), que crea su propia sesión desechable `mool-demo` con scripts falsos para probar la vista. El texto crudo de las pantallas tampoco se guarda en disco. Las únicas escrituras son estado propio de MoolMesh en `tmux.db` (visto, silenciado, orden y revisiones pendientes); la superficie de escritura nunca toca tmux, `events.db` ni datos de proveedores.

Fuente: `hub/tmux/__init__.py` (docstring del paquete), `hub/tmux/collector.py` (docstring del módulo, `collect_local`, `collect_remote`), `hub/tmux/store.py` (docstring del módulo), `hub/tmux/demo.py` (`create_demo`, `stop_demo`).

## 2. Qué se lee de tmux y cada cuánto

### La lista de panes: `list-panes`

Se ejecuta:

```
tmux list-panes -a -F '<formato>'
```

`-a` pide todos los panes de todas las sesiones. El formato tiene **21 campos** separados por tabulaciones. En este orden:

1. `session_name` — nombre de la sesión de tmux.
2. `window_index` — número de la ventana dentro de la sesión.
3. `window_name` — nombre de la ventana.
4. `window_id` — identificador de la ventana, por ejemplo `@3`.
5. `pane_id` — identificador del pane, por ejemplo `%35`.
6. `pane_index` — número del pane dentro de la ventana (el número real de tmux; el orden de la lista es por este número).
7. `pane_top` — fila visual del pane dentro de la ventana (sólo dato de posición).
8. `pane_left` — columna visual del pane dentro de la ventana (sólo dato de posición).
9. `pane_pid` — número de proceso (PID) del pane.
10. `pane_current_command` — comando que corre ahora en el pane (por ejemplo `bash` o `claude`).
11. `pane_current_path` — carpeta actual del pane.
12. `pane_active` — `1` si el pane está activo, `0` si no.
13. `pane_dead` — `1` si el proceso del pane terminó, `0` si no.
14. `window_activity` — momento de la última actividad de la ventana, en segundos desde el 1/1/1970 (epoch).
15. `pane_width` — ancho del pane en columnas.
16. `pane_height` — alto del pane en filas.
17. `window_active` — `1` si la ventana del pane es la ventana activa de su sesión, `0` si no.
18. `session_attached` — cantidad de clientes adjuntos a la sesión del pane.
19. `@mool-role` — opción de usuario de tmux opcional del pane; vacía salvo que la persona la haya fijado (sección "Rol opcional").
20. `@rol` — opción de usuario de tmux opcional del pane; rótulo visible (vacío salvo que la persona o una herramienta lo hayan fijado; se muestra en la tarjeta del pane).
21. `pane_title` — título del pane.

La línea se parte con un máximo de **20 separadores**, así el título (que puede tener tabulaciones) se queda entero como último campo. También se aceptan filas del formato anterior de **20 campos** (sin `@rol`: el rótulo queda vacío), del de **19 campos** (sin `@mool-role` ni `@rol`: el rol y el rótulo quedan vacíos), del de **17 campos** (sin `window_active` ni `session_attached`: quedan `False` y `0`) y del viejo de **15 campos** (sin `pane_top`, `pane_left`, `window_active` ni `session_attached`: las posiciones quedan en 0 y los dos últimos en `False`/`0`). Una línea que no tenga 21, 20, 19, 17 ni 15 campos, o que no se pueda convertir a número, se salta con un aviso en el log; las demás siguen.

### Rol opcional: `@mool-role`

El rol se lee **sólo** de la opción de usuario de tmux `@mool-role` (campo 19 de `list-panes`); nunca se infiere de nombres, carpetas ni comandos. tmux hereda las opciones de usuario, así que se puede fijar en un pane, una ventana o una sesión:

```bash
tmux set-option -p @mool-role silencioso   # un pane
tmux set-option -w @mool-role silencioso   # una ventana
tmux set-option -s @mool-role silencioso   # una sesión
```

El valor se recorta y se pasa a minúsculas. `auto` (el valor por defecto cuando está vacío) sigue la regla A de la sección 5; `supervisado` hace que todo turno terminado de ese pane pida revisión (`para_revisar`), sea cual sea su categoría, sujeto al vencimiento; `silencioso` hace que ningún turno terminado pida revisión. Cualquier otro valor se comporta como `auto`. El rol sólo cambia la decisión de revisión al terminar de la regla A; no silencia las condiciones rojas de atención como permiso, pregunta, error, trabado o muerto. El rótulo visible `@rol` (campo 20) es independiente de `@mool-role`: no cambia la política de revisión; sólo se muestra como chip sobrio en la tarjeta del pane y en el popover del tablero (`role_label` en `/api/tmux`).

Fuente: `hub/tmux/collector.py` (`LIST_FORMAT`, `parse_list_panes`), `hub/tmux/attention.py` (`ROLE_AUTO`, `ROLE_SUPERVISED`, `ROLE_SILENT`, `_wants_review`), `hub/tmux/model.py` (`PaneRaw.role`, `PaneRaw.role_label`).

### La lista de clientes: `list-clients`

Para saber si hay alguien mirando una sesión, en local se ejecuta:

```
tmux list-clients -F '#{client_session}	#{client_activity}'
```

Cada línea trae el nombre de la sesión y el momento de última actividad de ese cliente (epoch), separados por una tabulación. `parse_client_activity` se queda con el valor más alto por sesión. Si el comando falla o no hay clientes, el resultado es vacío y el barrido sigue. Ese valor se guarda en memoria como `client_activity` del pane (no tiene columna en la base) y se usa junto con `pane_active`, `window_active` y `session_attached` para marcar "visto" automáticamente (sección 5). En remoto va dentro del único `ssh`, al final, después de la marca `@@MOOL-CLIENTS@@` y con `2>/dev/null || true`.

### La captura de cada pane: `capture-pane`

Para cada pane listado se ejecuta:

```
tmux capture-pane -p -J -e -t <pane_id> -S -<líneas>
```

- `-p` imprime a la salida estándar (no muestra nada en la pantalla de tmux).
- `-J` une las líneas que están partidas por el ancho.
- `-e` conserva los códigos de color: se usan para reconocer la **sugerencia gris** que Claude Code precarga en su caja de entrada (texto atenuado, sin enviar) y descartarla.
- `-t` elige el pane objetivo.
- `-S -<líneas>` empieza `líneas` filas hacia atrás en el historial; el valor sale de `capture_lines` (por defecto **300**). El signo menos indica "hacia atrás" desde la parte visible.

Apenas se captura, el texto se **normaliza** (`screen.normalize`):

- en Claude, sólo la **última** línea que empieza con `❯` (aunque tenga espacios o un borde `│` delante) es la caja de entrada; las líneas `❯` anteriores son prompts ya enviados y se dejan como texto plano. En esa última línea se corta todo lo que viene después del código de texto atenuado (`ESC[2m`): esa es la sugerencia gris, y **nunca** se lee ni se manda. Se quitan los espacios no separables alrededor del `❯` y del texto.
- si esa línea tiene texto que la persona escribió y no envió, `screen.normalize` lo borra y deja solo `❯` (no conserva ni el texto ni ningún marcador).
- en OpenCode, la caja de entrada es el bloque de líneas `┃` que está justo encima del borde inferior `╹▀`; la última línea del bloque es el estado del agente y del modelo (no es entrada). `screen.typed_text` lee las líneas anteriores descartando los tramos atenuados o grises (el placeholder), y `screen.normalize` reemplaza cada línea de la caja por `┃` (sin texto ni marcador).
- el texto escrito real no sale de `hub/tmux/screen.py`: el colector sólo guarda su **hash SHA-1** en `input_hash` para detectar "tú escribiendo" (sección 5); no se guarda, no se muestra y no va a Qwen.
- después se borran todos los códigos de color y de control del resto de la pantalla.

Desde acá en adelante, "la captura" es este texto ya normalizado (sin colores, sin la sugerencia gris y sin nada de la caja de entrada: ni texto ni marcador).

Fuente: `hub/tmux/screen.py` (`normalize`, `typed_text`), `hub/tmux/collector.py` (`_input_hash`).

Si `capture-pane` falla en un pane, se registra un aviso y ese pane queda con contenido vacío; el resto del barrido sigue.

### Los procesos hijos de cada pane

`pane_current_command` no alcanza para saber qué corre de verdad dentro de un pane: muchas veces es el intérprete (`bash`, `python`, `node`) que lanzó otro programa o un script. Para reconocer la categoría y al agente, el colector mira también los procesos descendientes del pane:

- **Dónde se leen:** en local, después de `list-panes`, se corre `ps -eo pid=,ppid=,comm=,args=` (tiempo máximo **10 segundos**). En remoto, el mismo `ps` va dentro del único comando `ssh`, después de las capturas y de la marca `@@MOOL-PROCS@@`. Cada línea de `ps` se lee como `pid`, `ppid` (pid del padre), `comm` y `args`.
- **Qué se toma de cada proceso:** partiendo del `pane_pid`, se recorre el árbol de hijos por `ppid` (primero los hijos directos, después los suyos, en orden) y se guarda sólo el **nombre base** (`comm` sin ruta), sin argumentos. Los nombres repetidos no se repiten. Se corta a los **20 nombres**.
- **Intérpretes:** si un proceso es `bash`, `sh`, `zsh`, `python`, `python3` o `node`, además se guarda el nombre base del script que ejecuta: se separa `args` en palabras (como las separaría la terminal), se saltean las opciones que empiezan con `-`, y las opciones `-c`, `-m`, `-e` o `--eval` cortan la búsqueda (no hay script que anotar). Nunca se guardan los argumentos completos, sólo el nombre base del script.
- **`process_args` del registro:** el registro de patrones (sección 4) define subtextos `process_args` por agente. De los `args` de los descendientes, el colector guarda sólo los subtextos configurados que aparecen ahí sin distinguir mayúsculas (`descendant_proc_args`): únicos, en orden de agente, como máximo **20**, en memoria (`proc_args`); los argumentos completos nunca se guardan. Así se reconocen agentes que corren dentro de `node` u otro intérprete (por ejemplo `node …/codex`).
- Si `ps` falla o no devuelve nada, se registra un aviso y los panes quedan sin lista de procesos; la captura sigue igual.
- **Qué no se hace con esto:** los nombres de procesos, los `args` y los `proc_args` emparejados viven sólo en memoria durante el barrido; no se guardan en `tmux.db` y no salen en la API. Se usan para la categoría y para el mapeo de agentes.

Fuente: `hub/tmux/collector.py` (`descendant_procs`, `descendant_proc_args`, `parse_ps`, `_script_basename`, `_local_ps`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`), `hub/tmux/patterns.py` (`load_patterns`, `process_arg_needles`).

### Cada cuánto

- **Local:** el intervalo es `local_interval`, por defecto **5.0 segundos**. Corre en su propio hilo (`tmux-local`).
- **Remoto:** cada host de `hosts` tiene su hilo (`tmux-remote-<host>`) y usa `remote_interval`, por defecto **15.0 segundos**.
- En cada vuelta se hace el barrido y después se espera el intervalo; si un barrido falla se registra el error y el hilo sigue.

### Hosts remotos por SSH

Para cada host remoto se arma **un solo comando `ssh` por barrido**:

```
ssh -o BatchMode=yes -o ConnectTimeout=5 <ssh_options...> <host> sh -c '<script>'
```

- `BatchMode=yes` evita que SSH pida contraseña por teclado.
- `ConnectTimeout=5` corta la conexión si no responde en **5 segundos**.
- Luego van los `ssh_options` de la configuración, tal cual, antes del host.
- El proceso `ssh` completo tiene un tiempo máximo de **20 segundos** por defecto.
- El `<script>` se pasa a `sh -c` con comillas escapadas (`shlex.quote`).

El script remoto hace esto, en una sola conexión:

1. Prepara el `PATH` con `/opt/homebrew/bin:/usr/local/bin:$PATH` para encontrar `tmux` en macOS y Linux.
2. Corre `tmux list-panes -a -F '<formato>'`.
3. Imprime una marca `@@MOOL-CAPTURES@@`.
4. Vuelve a listar sólo los ids de pane (`#{pane_id}`) y, para cada uno, imprime `@@MOOL-PANE <id>@@` y corre `tmux capture-pane -p -J -e -t "<id>" -S -<líneas>`.
5. Imprime la marca `@@MOOL-PROCS@@` y corre `ps -eo pid=,ppid=,comm=,args=`.

Al volver, la salida se parte en la marca `@@MOOL-CAPTURES@@`: lo de antes es la lista de panes; lo de después se agrupa por cada `@@MOOL-PANE ...@@` y se une con saltos de línea para formar el contenido de cada pane.

### Qué pasa si un host no responde

Cada host tiene un estado (`status`) y un texto de error opcional (`error`):

| Estado | Cuándo ocurre |
|---|---|
| `ok` | El barrido funcionó. En un host remoto, además, hay al menos un pane. |
| `sin conexión` | Falló SSH remoto: timeout del proceso, error de sistema al lanzar `ssh`, o código de salida **255** de `ssh`. El campo `error` guarda la primera línea de `stderr` o `timeout` (o el texto del error del sistema). |
| `sin sesiones` | No hay servidor o sesiones de tmux, o no se listó ningún pane. En local: error de sistema o timeout del `list-panes`, o salida distinta de cero (salvo "command not found"). En remoto: salida distinta de cero con `no server running` o `error connecting`, salida cero con alguno de esos textos en `stderr`, o cero panes parseados. |
| `sin tmux` | No está el comando `tmux`: en local `FileNotFoundError` o `stderr` con `command not found`; en remoto `stderr` con `tmux: not found` o `command not found`. |

Un host que falla no frena a los demás: cada host tiene su hilo y su estado queda guardado en la base y en el documento de la API. El estado y el error se muestran como aviso en la vista.

Fuente: `hub/tmux/collector.py` (`LIST_FORMAT`, `parse_list_panes`, `parse_ps`, `descendant_procs`, `descendant_proc_args`, `_script_basename`, `_local_ps`, `capture_args`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`), `hub/tmux/service.py` (`TmuxService.start`, `TmuxService._loop`, `TmuxService.sweep_local`, `TmuxService.sweep_remote`), `hub/tmux/model.py` (`HostStatus`).

## 3. Qué se guarda y qué no

La base es un archivo SQLite (una base de datos en un solo archivo) separado: `~/.moolmesh/tmux.db`. No toca `events.db`, `workspace.db` ni `github.db`.

### Tablas y columnas

**`hosts`** — una fila por host:

- `host`: nombre del host (el nombre de esta máquina para el local, o el alias SSH para los remotos).
- `local`: `1` si es esta máquina, `0` si es remoto.
- `status`: estado del host (`ok`, `sin conexión`, `sin sesiones`, `sin tmux`).
- `error`: texto de error del último barrido (o vacío).
- `scanned_at`: cuándo se escaneó, en segundos desde 1970 (epoch).

**`panes`** — una fila por pane, con la foto actual:

- `key`: identificador estable `<host>/<pane_id>`.
- `host`, `session`, `window_index`, `window_name`, `window_id`, `pane_id`, `pane_index`: ubicación del pane en tmux.
- `pane_top`, `pane_left`: posición del pane dentro de la ventana (fila y columna), dato de posición para un croquis; no define el orden (el orden es por `pane_index`).
- `pid`: proceso del pane.
- `command`: comando actual.
- `path`: carpeta actual.
- `title`: título del pane.
- `active`, `dead`: indicadores de pane activo y pane terminado.
- `window_activity`: marca de actividad de la ventana.
- `width`, `height`: tamaño en columnas y filas.
- `state`: estado calculado (ESPERA, ACTIVO, QUIETO, ERROR, MUERTO, TRABADO).
- `light`: color del semáforo (`rojo`, `ambar`, `verde`, `gris`).
- `reasons_json`: lista de motivos cortos guardada como JSON (un texto con corchetes y comillas; se lee como lista).
- `content_hash`: huella digital (hash) de la pantalla que se capturó en ese barrido.
- `changed_at`: cuándo cambió la pantalla por última vez (epoch).
- `project`: nombre de la carpeta del proyecto, o `hidden:<hash>` si se ocultan nombres, o vacío si es privado.
- `location`: la etiqueta legible de dónde está parado (sección 4), o vacío si es privado.
- `category`: la categoría calculada del pane (sección 4), una de `agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh`, `otro`; puede ser corregida por el LLM.
- `private`: `1` si la ruta cae en la lista de privacidad.
- `agent_json`: datos del agente mapeado en ese pane (proveedor, id de sesión, nombre, estado, confianza y último evento) en JSON, o nulo.
- `updated_at`: cuándo se guardó esta fila (epoch del barrido).

**`phrases`** — una frase por pane pedida al LLM:

- `key`: el pane.
- `text`: la frase en español.
- `light`: columna heredada del semáforo por LLM; las frases nuevas la guardan nula porque el LLM ya no propone color (sección 5).
- `reason`: el motivo que propuso el LLM.
- `generated_at`: cuándo se generó (epoch).
- `server`: nombre del servidor LLM que respondió.
- `content_hash`: hash de la pantalla desde la que se generó.
- `detail`: los datos concretos que devolvió el LLM (hasta 300 caracteres).
- `error`: último error al refrescar la frase (si hubo).
- `llm_category`: la categoría que corrigió el LLM (una de las nueve, o vacío si no corrigió nada).
- `llm_category_cmd`: la firma de comando y procesos para la que valía esa corrección; si cambia, la corrección se descarta.

**`summaries`** — un resumen por ventana:

- `key`: `<host>/<session>/<window_id>`.
- `text`: el resumen corto (cortado por palabra a 120 caracteres).
- `generated_at`: cuándo se generó (epoch).
- `server`: servidor LLM que respondió.
- `error`: error del último intento.
- `bullets_json`: lista JSON de hasta 4 viñetas cortas (cada una de hasta 160 caracteres, encabezada por el `role_label` del pane si existe).
- `full_text`: texto más largo del resumen (hasta 400 caracteres).
- `pane_ids_json`: lista JSON de las claves de pane cubiertas por el resumen, en orden de índice de tmux.
- `revision`: entero que sube con cada regeneración; `0` en filas migradas de versiones anteriores.

Las columnas v2 son aditivas (`_migrate_columns` las agrega con `ALTER TABLE` al abrir una base vieja); las filas viejas conservan su texto y quedan con extras vacíos y revisión `0`.

**`history`** — historial compacto de cambios:

- `id`: número autoincremental.
- `ts`: momento del cambio (epoch).
- `key`: el pane.
- `state`: estado en ese momento.
- `light`: color en ese momento.

Se agrega una fila a `history` cuando un pane aparece por primera vez o cuando su `state` o su `light` cambian respecto del guardado anterior de ese host. No se guarda una fila por cada barrido si nada cambió.

**`tmux_seen`** — marcas de "visto" por pane y por finalización:

- `pane_key`: el pane (`<host>/<pane_id>`).
- `finished_at`: el momento de finalización de la actividad que se marcó como vista (epoch). La clave primaria es `(pane_key, finished_at)`: cada finalización distinta tiene su propia marca.
- `seen_at`: cuándo se marcó como visto (epoch).
- `source`: cómo se marcó: `tmux` (automático por actividad de un cliente o por typing) o `web` (botón manual o abrir el popover en la página).

**`tmux_review`** — terminaciones "para revisar" pendientes que sobreviven a un reinicio:

- `pane_key`: el pane (`<host>/<pane_id>`); clave primaria, así que hay una terminación pendiente por pane.
- `finished_at`: momento de terminación del turno que espera revisión (epoch).

Cada vez que cambia el conjunto pendiente, `save_reviews` reemplaza la tabla entera (`DELETE` + insert); al arrancar, `load_reviews` alimenta `AttentionTracker.restore_reviews`. Una terminación restaurada se usa sólo si es más nueva que `review_expires` (por defecto 60 min, sección 5); una terminación ya vista (`tmux_seen`) sigue vista y una vencida se descarta. La tabla refleja el conjunto pendiente actual: se achica o queda vacía cuando los panes se marcan vistos, dejan de ser elegibles, vencen o desaparecen.

**`tmux_muted`** — ventanas silenciadas desde la página:

- `key`: clave de la ventana (`<host>:<sesión>:<nombre de ventana>`, la misma `mute_key` de la API).
- `muted_at`: cuándo se silenció (epoch).

**`tmux_order`** — orden propio de las tarjetas de pestaña, por sesión:

- `scope`: `<host>:<sesión>`.
- `keys`: lista JSON de claves de ventana (`mute_key`) en el orden a mostrar. Las ventanas que hoy no existen conservan su lugar en la lista por si vuelven. Con `hide_project_names`, la API sirve claves con hash (`host:sesión:#<sha1(name)[:10]>`) y los POST las resuelven a la clave real.
- `updated_at`: cuándo se guardó (epoch).

**`tmux_feed`** — eventos de contenido para el historial del panel en vivo:

- `ts`: momento del evento (epoch).
- `pane_key`: el pane (`<host>/<pane_id>`).
- `kind`: `frase`, `escribiendo` o `indicacion`.
- `text`: para `frase`, la frase ya redactada (nunca la pantalla); para `escribiendo`, el hecho fijo `tú escribiendo`; para `indicacion`, `📨 recibió indicación (tuya|automática): <primeros 80 caracteres redactados>` (sólo el prefijo en panes privados o en el respaldo sin texto).
- `window_key`: clave real de la ventana (`host:sesión:ventana`) al momento del evento.
- `category`: categoría del pane al momento del evento.
- `tmux_id`: `ventana.pane` al momento del evento.
- Índice `idx_tmux_feed_ts` sobre `ts` para ordenar y paginar por tiempo.

`tmux_feed` guarda el contenido ya redactado de una frase, el hecho de que alguien está escribiendo o una indicación recibida (`save_indication_event`), **nunca** el texto escrito en la caja ni la pantalla; respeta la lista de privacidad de la vista (sección 7: un pane privado aporta su frase de metadatos y las indicaciones van sin texto) y `hide_project_names`. Las indicaciones del mismo pane dentro de 10 s se colapsan en una sola fila. Las tablas nuevas son estado propio de MoolMesh: sólo viven en `tmux.db`. No son texto de pantalla, no se tocan desde tmux y no se relacionan con `events.db`, `workspace.db` ni `github.db`. `tmux_seen`, `tmux_review`, `tmux_muted`, `tmux_order` y `tmux_feed` tampoco se modifican al leer datos de proveedores.

### Retención y permisos

- `prune(days, now)` borra de `history` y de `tmux_feed` las filas con `ts` anterior a `now - days * 86400` (86400 segundos por día). `history_days` es **7** por defecto y `feed_hours` se limita a `history_days * 24`. En la misma llamada, `prune_seen(now)` borra de `tmux_seen` las filas con `seen_at` anterior a `now - 2 * 86400` (dos días). `tmux_muted` y `tmux_order` no se podan: una ventana silenciada sigue silenciada hasta que se reactive o se borre su fila, y un orden guardado conserva claves de ventanas ausentes. `tmux_review` tampoco se poda por antigüedad; se reemplaza cuando cambia el conjunto pendiente y las entradas restauradas sólo se respetan mientras sean más nuevas que `review_expires`.
- La poda se intenta como mucho una vez por hora (cuando pasaron **3600 segundos** desde la última), desde el hilo que refresca las frases.
- El archivo de la base se deja con permisos `0600`: sólo su dueño puede leerlo o escribirlo. Si no se puede cambiar el permiso, se registra un aviso.
- Al guardar un barrido, se actualizan `hosts` y `panes`, y se borran de `panes` los panes de ese host que ya no aparecen. Las frases y resúmenes se guardan cuando se generan; las marcas de visto, revisión y silenciado se guardan cuando ocurren (automática o manualmente).

### Lo que nunca se guarda

- **El texto de la pantalla** capturado por `capture-pane` no tiene columna en ninguna tabla y no se guarda en disco. Al cargar las vistas desde la base, el contenido de cada pane queda vacío. La cola que muestra `/api/tmux/pane` se arma en memoria con la última captura y se redacta; si el proceso se reinicia, se pierde hasta el próximo barrido.
- **El texto escrito en la caja de entrada** nunca sale de `screen.py`: el colector guarda sólo su hash SHA-1 en `input_hash` (en memoria) para la detección de typing; `screen.normalize` borra el texto de la caja (deja solo `❯` o `┃`, sin marcador). No se guarda en `tmux_feed` ni en otra tabla, no sale por la API y no va a Qwen; `tmux_feed` guarda sólo la frase ya redactada, el hecho fijo `tú escribiendo` o el evento de indicación.
- **Los nombres y argumentos de procesos hijos** (`descendant_procs`, `descendant_proc_args`) viven sólo en memoria durante el barrido; no tienen columna en la base y no salen en la API.
- La clave de la API del LLM no se guarda en `tmux.db` ni en `config.toml`: se lee al vuelo desde `key_env`, `key_file` y `key_var` (ver sección 7).
- Sí se guardan metadatos como la ruta (`path`), el título (`title`), el comando (`command`), el nombre de proyecto (`project`) y la categoría (`category`); no son "texto de pantalla".

Fuente: `hub/tmux/store.py` (`_SCHEMA`, `TmuxStore.__init__`, `save_sweep`, `save_phrase`, `clear_llm_category`, `save_summary`, `load_views`, `mark_seen`, `load_seen`, `save_reviews`, `load_reviews`, `prune_seen`, `set_muted`, `load_muted`, `add_feed_event`, `save_indication_event`, `load_feed`, `load_feed_phrase_times`, `prune`), `hub/tmux/model.py` (`PaneRaw`, `Phrase`, `AgentLink`), `hub/tmux/attention.py` (`AttentionTracker.restore_reviews`, `AttentionTracker.pending_reviews`), `hub/tmux/service.py` (`TmuxService.__init__`, `TmuxService._update_attention_locked`, `TmuxService._phrases_loop`, `TmuxService.refresh_phrases`, `TmuxService._apply_categories`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/collector.py` (`descendant_procs`, `descendant_proc_args`).

## 4. Los estados de un pane

Los estados posibles son **ESPERA, ACTIVO, QUIETO, ERROR, MUERTO y TRABADO**. Se evalúan en orden y gana la primera regla que coincide. Los patrones de texto salen del registro de patrones (sección "Registro de patrones" abajo): `[general]` se aplica a todo pane y `[agents.<name>]` suma los patrones propios del agente detectado.

1. **MUERTO** — tmux dice que el pane está muerto (`pane_dead` = 1). Motivo: `proceso terminado`.
2. **ESPERA** — pide permiso o pregunta. Se miran las últimas **15 líneas no vacías** de la captura contra `[general] needs_you` más las expresiones `needs_you` del agente detectado. Los patrones genéricos por defecto son `\(y/n\)`, `\[y/N\]`, `\[Y/n\]`; los de cada agente están en la tabla de abajo (por ejemplo `Permission required`, `Allow once`, `Allow always`, `Do you want to`). Motivo: `pide permiso`.
3. **ERROR** — se miran las últimas **6 líneas no vacías** contra `[shell] error` (sólo si el comando es un shell de `[categories] shells`) más las expresiones `error` del agente detectado. Patrones de shell por defecto: `Traceback \(most recent call last\)|^\s*\w*Error:|^error[:\[]|FAILED|command not found|Segmentation fault`; las listas `error` de los agentes están vacías por defecto. Motivo: `error al final`. Si no se detecta un shell ni un agente con patrones de error, esta regla no se evalúa.
4. **ACTIVO / TRABADO** — se miran las últimas **15 líneas no vacías** contra `[general] working` más las expresiones `working` del agente (por defecto `esc (to )?interrupt`, sin distinguir mayúsculas; Gemini y Qwen además incluyen `esc (to )?cancel`). Si alguna coincide:
   - si `now - since < 600` segundos (**10 minutos**), el estado es **ACTIVO**;
   - si `now - since >= 600` segundos (**10 minutos**), el estado es **TRABADO** y el motivo es `sin cambios hace N min`, donde N son los minutos enteros (`(now - since) // 60`).
5. **QUIETO** — es el estado por defecto (inactivo). Tiene varios casos:
   - Si el pane es un **agente** según el registro de patrones (`commands`, nombre base de un proceso hijo o `process_args`; por defecto: `claude`, `opencode`, `codex`, `gemini`, `qwen`, `pi`, `cursor-agent`, `cursor`, `agy`/`antigravity`) y `now - since < 7200` segundos (**120 minutos**, 2 horas): estado QUIETO, color ámbar, motivo `terminó, espera instrucción`. Si pasaron 7200 segundos o más, no entra otra regla: queda QUIETO y gris, sin motivo.
   - Si **no** es un shell (y no es de agente, porque esa rama ya se tomó): si `now - since >= 600` segundos (**10 minutos**) queda QUIETO, color ámbar, motivo `sin salida hace N min`; si pasó menos, QUIETO, color verde, motivo `trabajando`.
   - Si es un shell (`[categories] shells`) y no apareció ninguna señal anterior: QUIETO, color gris, sin motivo.

`now` es la hora actual, `changed_at` es el momento del último cambio detectado de la pantalla (sección 6) y `since` es el inicio del tramo sin cambios actual. Si la ruta del pane es privada, además se agrega el motivo `oculto por privacidad` y el proyecto queda vacío, sin cambiar el estado ni el color.

Fuente: `hub/tmux/signals.py` (`SignalTracker._evaluate`, `bottom`, `_normalized_screen`, `_minutes`), `hub/tmux/patterns.py` (`Patterns.find_agent`, `Patterns.is_shell`, `load_patterns`), `hub/tmux/model.py` (`STATES`).

### Dónde está parado cada pane (ubicación)

Cada pane lleva una etiqueta legible de su carpeta actual (`location`), nunca la ruta completa:

- `/` → `raíz del sistema`; la carpeta personal → `home`; `/tmp` o algo debajo → `/tmp`.
- En la máquina local se sube desde la carpeta buscando una que tenga `.git` (sin pasar de la carpeta personal ni de `/`); si la hay → `proyecto <nombre>`.
- Si no hay proyecto: dentro de la carpeta personal, a 1 o 2 niveles → `~/<ruta>`; más hondo, o fuera de la carpeta personal → `carpeta <nombre>`.
- En hosts remotos no se toca el disco: solo las reglas de `/`, carpeta personal (`/home/<usuario>` o `/Users/<usuario>`), `/tmp` y `carpeta <nombre>`.
- Los nombres pasan por `hide_project_names`; un pane privado (según la lista de privacidad de la vista, sección 7) queda sin ubicación.

Fuente: `hub/tmux/location.py` (`describe`), `hub/tmux/signals.py` (`SignalTracker._evaluate`).

### Categorías de pane

Cada pane recibe una categoría programática (sin LLM) con `categorize(command, procs, title, proc_args=None, patterns=None)`, mirando el comando, los nombres de procesos hijos y el título; el vocabulario y las listas por defecto salen de `[categories]` del registro de patrones. Todo se compara en minúsculas y sin tildes; de cada nombre se toma sólo el último tramo después de `/`. Se evalúan en este orden y gana la primera regla:

| Categoría | Cómo se detecta (en orden) | Cómo se ve en la página |
|---|---|---|
| `agente` | El registro de patrones encuentra un agente por el comando, el nombre de un proceso hijo o un `process_args` (`patterns.find_agent`; la llamada programática del servicio pasa comando, procesos y título, así que un agente `node` reconocido sólo por `process_args` lo detecta `SignalTracker` para los estados y `categorize` cuando recibe `proc_args`). Agentes por defecto: `claude`, `opencode`, `codex`, `gemini`, `qwen`, `pi`, `cursor-agent`/`cursor`, `antigravity`/`agy`. | Tarjeta completa: `tmux_id`, proveedor, frase destacada, `detail` de hasta 3 líneas con “ver más” que abre el popover, ubicación y enlace a la sesión. Si la confianza es `probable` muestra el chip `probable` (tooltip: “mapeo por carpeta y actividad”); si hay último evento, “último evento hace X”. |
| `monitor_sistema` | Algún nombre está en `system_monitors`: `htop`, `btop`, `top`, `nvtop`, `glances`, `atop`, `sensors`, `nvidia-smi` por defecto. | Una sola línea monoespaciada: `tmux_id`, punto de color y frase; sin detalle visible. |
| `monitor_flujo` | Algún nombre contiene una palabra de `flow_words` (`monitor`, `status`, `dashboard`, `watch` por defecto), o el título contiene alguna de esas palabras. | Una sola línea corta: `tmux_id`, punto y frase, con letra más chica. |
| `servidor` | Algún nombre está en `log_commands` (`tail`, `journalctl`, `less`, `lnav`) o contiene una palabra de `server_words` (`log`, `serve`, `server`, `daemon`), o está en `server_commands` (`uvicorn`, `gunicorn`, `node`); o algo contiene `http.server` (nombre, comando o título); o hay un nombre de `package_runners` (`npm`, `pnpm`, `yarn`) con `dev` o `start` entre los nombres o palabras del comando. | Una línea: `tmux_id`, punto, comando y frase. |
| `editor` | Algún nombre está en `editors`: `vim`, `nvim`, `nano`, `emacs`, `hx`. | Compacta: una línea. |
| `ssh` | Algún nombre está en `ssh`: `ssh`, `mosh`. | Compacta: una línea. |
| `shell_inactiva` | El comando base está en `shells` (`bash`, `zsh`, `sh`, `fish`, `dash`) y todos los procesos hijos conocidos también son shells (o no hay procesos). | Mínima: una fila chica o chip `tmux_id · shell · <ubicación>`, en gris tenue. |
| `shell_ejecutando` | El comando base no está vacío y no cayó en ninguna categoría anterior (por ejemplo, un shell con un proceso hijo que no es shell o cualquier otro comando). | Media: `tmux_id`, comando y frase en una o dos líneas. |
| `otro` | No hubo comando base. | Compacta: una línea. |

Todas las tarjetas se apilan en una columna dentro de la tarjeta de pestaña, en orden de índice de pane, y todas abren el popover al hacer clic; un rótulo chico de categoría ayuda a leerlas de un vistazo.

**Corrección del LLM (`categoria`):** el JSON puede traer la categoría corregida. Si es un texto y, en minúsculas y sin espacios, coincide con una de las nueve categorías, `phrase_for_pane` la guarda en `llm_category`; si no, queda vacío. El servicio la aplica sólo si difiere de la programática y firma con `llm_category_cmd`: comando sin espacios y, si hay procesos, `|` seguido de los nombres de procesos ordenados y sin repetir. Esa corrección se reutiliza mientras la firma no cambie; si cambia el comando o los procesos, se descarta y se borra de `phrases` (`clear_llm_category`). Si la categoría corregida coincide con la programática o no es válida, no se guarda como corrección.

Fuente: `hub/tmux/category.py` (`categorize`, `_fold`, `_base`, `_is_server`), `hub/tmux/patterns.py` (`Categories`, `Patterns.find_agent`, `load_patterns`), `hub/tmux/service.py` (`_category_signature`, `_programmatic_category`, `_apply_categories`, `_resolve_category`, `_clear_stored_category`), `hub/tmux/llm.py` (`_llm_category`, `_validated_phrase`, `phrase_for_pane`), `hub/tmux/store.py` (`clear_llm_category`, `_SCHEMA`), `hub/dashboard/static/tmux.html` (`renderPane` y estilos `pane-cat-*`).

### Registro de patrones: defaults y overrides del usuario

La detección de agentes y los patrones de texto salen de un registro TOML, leído con `tomllib` de la biblioteca estándar de Python (sin dependencia extra). Los defaults vienen dentro del paquete en `hub/tmux/patterns_default.toml`; un archivo opcional del usuario en `~/.moolmesh/tmux-patterns.toml` (o `DEFAULT_USER_PATH`) se fusiona encima. El resultado se cachea por ruta y fecha de modificación (y tamaño) del archivo del usuario; `clear_cache()` limpia la caché.

**Estructura.** El archivo tiene estas tablas y claves:

- `version = 1`.
- `[general]`: `needs_you`, `working` — listas de expresiones regulares que se suman a todo pane, corra lo que corra.
- `[agents.<name>]`: `commands` (alias del ejecutable o nombre base), `process_args` (subtextos de argumentos de descendientes), `needs_you`, `working`, `error` (listas de expresiones regulares) y `verificado` (booleano).
- `[shell]`: `error` — lista de expresiones regulares para las últimas líneas de un pane shell (sección 4).
- `[question]`: `asks` (frases de decisión) y `options` (expresión de línea de opción); `hub/tmux/question.py` usa el primer patrón de `options` y exige al menos dos líneas que coincidan (sección 5).
- `[categories]`: `flow_words`, `system_monitors`, `log_commands`, `server_words`, `server_commands`, `package_runners`, `editors`, `ssh`, `shells` — el vocabulario de las categorías de pane de arriba.

**Regla de fusión**, por tabla y por clave: una lista del usuario **reemplaza** la lista por defecto de esa clave; una clave terminada en `_extra` **suma** su lista a la lista por defecto (por ejemplo `needs_you_extra` o `flow_words_extra`); un escalar (`verificado`) reemplaza el valor por defecto; una tabla nueva `[agents.<name>]` agrega un agente nuevo. Las tablas o claves desconocidas se registran en el log y se ignoran. Un TOML ilegible, un valor que no es lista o una expresión regular inválida registran un aviso y vuelven a los defaults del paquete; nunca lanzan excepción.

**Detección.** `patterns.find_agent(command, procs, proc_args)` compara el nombre base del comando en minúsculas contra los `commands` de cada agente, después cada nombre base de proceso hijo, después cada subtexto de `process_args` contra los argumentos emparejados de descendientes (sin distinguir mayúsculas); gana la primera coincidencia en el orden del archivo. `patterns.is_shell(command)` usa `[categories] shells`. Las expresiones son patrones de Python `re` compilados tal cual (usar `(?i)` en línea para no distinguir mayúsculas); `process_args` son subtextos planos, no expresiones regulares.

**Qué se detecta hoy por agente** (defaults de `patterns_default.toml`; `verificado = true` significa que esas pantallas reales se observaron en la máquina de desarrollo, el resto son defaults de mejor esfuerzo):

| Agente | `commands` | `process_args` | `needs_you` (expresión; sin distinguir mayúsculas donde se indica) | `working` | `verificado` |
|---|---|---|---|---|---|
| `claude` | `claude` | — | `Permission required`, `Allow once`, `Allow always`, `Do you want to` | `(?i)esc (to )?interrupt` | `true` |
| `opencode` | `opencode` | `/opencode`, `opencode-ai` | igual que Claude | `(?i)esc (to )?interrupt` | `true` |
| `codex` | `codex` | `/codex`, `@openai/codex`, `codex-cli` | `(?i)\ballow (once|always|for this session)\b`, `(?i)do you want to`, `(?i)would you like to run` | `(?i)esc (to )?interrupt` | `false` |
| `gemini` | `gemini` | `gemini-cli`, `@google/gemini-cli` | `(?i)\ballow (once|always|for this session)\b`, `(?i)do you want to`, `(?i)permission required` | `(?i)esc (to )?(interrupt|cancel)` | `false` |
| `qwen` | `qwen` | `qwen-cli`, `@qwen/qwen-code`, `/qwen` | igual que Gemini | `(?i)esc (to )?(interrupt|cancel)` | `false` |
| `pi` | `pi` | `@mariozechner/pi-coding-agent`, `pi-coding-agent` | igual que Gemini | `(?i)esc (to )?interrupt` | `false` |
| `cursor-agent` | `cursor-agent`, `cursor` | `cursor-agent` | igual que Gemini | `(?i)esc (to )?interrupt` | `false` |
| `agy` | `agy`, `antigravity` | `/agy`, `antigravity` | igual que Gemini | `(?i)esc (to )?interrupt` | `false` |

Defaults de `[general]`: `needs_you = ['\\(y/n\\)', '\\[y/N\\]', '\\[Y/n\\]']`, `working = ['(?i)esc (to )?interrupt']`. Los de `[shell] error` son los seis patrones listados en la sección 4. Los de `[categories]` son las listas de la tabla de arriba. Los de `[question] asks` incluyen frases de decisión en español (`¿autorizo…?`, `¿querés que…?`, `elegí cuál…`, `decime si…`) y en inglés (`should i`, `shall i`, `do you want me to`, `would you like me to`, `want me to`, `which option/one do/would you`, `can i proceed`, `may i proceed`, `ok to proceed`, `let me know which/if you want`); `[question] options` por defecto es `^\s*(\(?[1-9][.)]|[a-d][.)]|[-*•]\s*\(?[1-9][.)])\s+\S`.

Fuente: `hub/tmux/patterns.py` (`DEFAULT_USER_PATH`, `AgentPatterns`, `Categories`, `Patterns`, `load_patterns`, `clear_cache`, `_merge_user`, `_merge_section`, `_build_patterns`, `_compile_list`), `hub/tmux/patterns_default.toml`, `hub/tmux/collector.py` (`descendant_proc_args`), `hub/tmux/signals.py` (`SignalTracker._evaluate`), `hub/tmux/question.py` (`registry_rules`), `hub/tmux/category.py` (`categorize`).

## 5. El semáforo, regla por regla

El semáforo del Modelo B tiene **dos ejes independientes** por pane: **actividad** (`trabajando`, `quieto`, `muerto`) y **atención** (`te_necesita`, `para_revisar`, `nada`). El color que se ve es una combinación de ambos; la atención roja manda sobre cualquier actividad. El LLM ya no propone color: sólo aporta la frase, el detalle y la corrección de categoría, y el color lo fijan la atención y la actividad con histéresis.

**Actividad.** Las señales se evalúan en este orden de autoridad:

1. **Muerto:** si `pane_dead` = 1, la actividad es `muerto` y no trabaja.
2. **Claude exacto inactivo:** si el pane está mapeado a Claude con confianza `exacto` y el estado de la sesión de Claude es `idle`, no trabaja (actividad `quieto`, salvo que esté muerto).
3. **Claude exacto ocupado:** si el estado de la sesión de Claude es `busy` o `shell`, trabaja (`trabajando`).
4. **Resto:** trabaja si hubo una señal de actividad reciente. El instante de última actividad (`last_activity_at`) se actualiza con: un cambio de huella de la pantalla; un evento nuevo del agente mapeado (su `last_event_at` más nuevo que el anterior, acotado a `now`); una señal de trabajo en pantalla (`esc to interrupt`, estado `ACTIVO` o `TRABADO`); o el estado `busy`/`shell` de Claude. Si no está muerto ni Claude inactivo, trabaja mientras `now - last_activity_at < green_exit`; si nunca hubo señal, queda `quieto`.

En el primer barrido de un pane se inicializa el reloj de progreso (`last_progress_at = now`), pero `last_activity_at` queda nulo hasta que aparezca la primera señal. Además se sigue el fin de la última tanda de trabajo: cuando el pane deja de trabajar (y no hay error activo) se guarda `finished_at = now`; si vuelve a trabajar, `finished_at` se borra salvo que haya un error en curso.

**Atención.** Se evalúa en este orden; la primera condición que coincide gana:

| Prioridad | Condición | Atención | Motivo |
|---|---|---|---|
| 1 | `pane_dead` = 1 | `te_necesita` | `te necesita: proceso terminado` |
| 2 | El estado del pane es `ESPERA` (pide permiso o pregunta) | `te_necesita` | `te necesita: pide permiso` |
| 3 | `TRABADO`: la señal de trabajo sigue en pantalla, no es Claude inactivo/ocupado, y pasó `stuck` sin progreso | `te_necesita` | `te necesita: trabado` |
| 4 | Error al final (`estado ERROR`) y pasó menos de `error_red` desde que empezó el error | `te_necesita` | `te necesita: error al final` |
| 5 | Agente quieto cuyo último mensaje, posterior al del usuario, termina con una pregunta para el usuario, y no está visto | `te_necesita` | `te necesita: te hizo una pregunta` |
| 6 | Terminó (`finished_at` no nulo), no está visto, y corresponde revisarlo: la regla A lo permite, la categoría es `agente` o `shell_ejecutando` o hay un error en curso, y pasó menos de `review_expires` | `para_revisar` | `para revisar: terminó hace N min` (minutos enteros) |
| 7 | Ninguna de las anteriores | `nada` | — |

El motivo que se muestra siempre en palabras: si ninguna condición de atención dejó motivo, es `trabajando` cuando la actividad es `trabajando` y `quieto` en cualquier otro caso. En un pane privado el motivo de la pantalla se reemplaza por `oculto por privacidad`.

**Regla A: cuándo un turno terminado pide revisión.** Cuando un pane deja de trabajar (y no hay un error activo) se guarda `finished_at = now`, y el tracker decide si esa terminación pide revisión con `_wants_review(role, origin)`:

- **Rol (`@mool-role`, opcional):** `silencioso` nunca pide revisión; `supervisado` siempre pide; `auto` (el default, también para vacío o desconocido) sigue la regla del origen. El rol se lee sólo de la opción de usuario de tmux (sección 2) y nunca se infiere.
- **Origen de la última indicación:** `tuya` cuando ese pane tuvo `typing` en los **30 s** previos (`INDICATION_TYPING_WINDOW`; para eventos de indicación se usa `last_typing_at` y el respaldo por caja vaciada dentro de la misma ventana), si no `automática`. Un pane sin indicación detectada tiene origen **desconocido**, que cuenta como `tuya`: conservador, pide revisión.
- Así, un turno terminado queda ámbar (`para_revisar`) sólo si la última indicación fue tuya o de origen desconocido. Si la indicación fue automática (por ejemplo inyectada con `send-keys` u otro proceso, sin typing en los 30 s previos), la terminación queda **gris**. Las indicaciones automáticas igual entran al historial como eventos `indicacion`.
- Sólo es elegible si hay un error en curso o la categoría del pane es `agente` o `shell_ejecutando`, y mientras `now - finished_at < review_expires`. `review_expires` es `[tmux] review_expires_minutes` × 60; por defecto son **60 minutos** (**3 600 s**, 1 h).
- **Persistencia:** el tracker expone `pending_reviews()` (clave de pane → `finished_at` de cada `para_revisar` pendiente ahora, salvo las revisiones originadas en error). Cuando ese conjunto cambia, el servicio lo guarda entero en `tmux_review` (`save_reviews`); al arrancar carga la tabla (`load_reviews`) y llama a `restore_reviews`. Una terminación restaurada se respeta sólo mientras sea más nueva que `review_expires`; las marcas de `tmux_seen` la siguen limpiando si ya estaba vista, y marcarla vista la saca del conjunto pendiente y de la tabla.

Las preguntas detectadas en el último mensaje del agente son rojas independientemente del rol; no son revisión.

**Error al final.** El error empieza cuando el estado del pane es `ERROR`; `error_since` se fija la primera vez y `finished_at` también. Mientras `now - error_since < error_red`, la atención es `te_necesita` por error. El error se limpia cuando el pane vuelve a trabajar o cuando cambia la huella de la pantalla (si vuelve a trabajar, también se borra `finished_at`). Si el error queda como origen de una finalización, la revisión posterior entra por la regla 6 aunque la categoría no sea agente ni shell.

**Pregunta para el usuario.** Un agente quieto cuyo último mensaje (posterior al último mensaje del usuario) termina con una pregunta para el usuario se pone rojo con motivo `te necesita: te hizo una pregunta`:

- **De dónde sale:** sólo de agentes locales mapeados con sesión en `~/.moolmesh/events.db` (sólo lectura). `last_agent_turns(session_ids, db_path)` hace dos consultas para todas las sesiones y, por sesión, toma el último evento `assistant` sólo si su id es mayor que el id del último evento `user` (las sesiones cuya última palabra es del usuario se saltean). El texto es `event_content.full_text`, o `events.summary` si no hay contenido, recortado a los últimos **2 000** caracteres (`max_chars`). El servicio lo recalcula como mucho cada **15 s** (`EVENT_TIMES_TTL`) o si cambia el conjunto de ids de sesión (`TmuxService._refresh_questions`).
- **Qué se mira:** sólo el **último párrafo** de ese texto — el último bloque de líneas no vacías. Si ese bloque es una lista de opciones, se incluye también el bloque de arriba (ahí suele estar la pregunta). Una pregunta retórica a mitad del texto no cuenta.
- **Fuerte (`fuerte`)** — o al menos **2** líneas de opción coinciden con `[question] options` (por defecto `^\s*(\(?[1-9][.)]|[a-d][.)]|[-*•]\s*\(?[1-9][.)])\s+\S`) y el texto mirado contiene `?` o coincide con una frase de decisión; o coincide alguna frase de `[question] asks` (sin distinguir mayúsculas). Los asks por defecto cubren español `¿autorizo…?`, `¿querés que…?`, `elegí cuál…`, `decime si…`, `¿cuál preferís…?` e inglés `should I`, `shall I`, `do you want me to`, `would you like me to`, `want me to`, `which option/one do/would you`, `can I proceed`, `may I proceed`, `ok to proceed`, `let me know which/if you want`.
- **Débil (`debil`)** — después de quitar el marcado final (`*_`)"'»”`), el texto mirado termina con `?`.
- **Cuándo aplica:** el pane tiene que estar quieto (`activity != trabajando`), no muerto, y con categoría `agente`. El momento de la pregunta (`asked_at`) pasa a ser el `finished_at` del pane, así que una marca de visto tiene que coincidir con ese momento. Queda rojo hasta que se **ve** (el popover, "marcar todo visto", typing o una marca automática de cliente para ese momento) o hasta que la pregunta desaparece: una **indicación nueva** (mensaje nuevo de usuario en `events.db`, o una indicación) hace que el usuario sea la última palabra, así que la sesión ya no da pregunta; otra pregunta posterior da un momento nuevo no visto y vuelve a ponerse rojo.
- **Hoy las preguntas fuertes y las débiles ponen rojo el pane:** en la duda, rojo. La confirmación con el LLM de las preguntas dudosas queda **pendiente**; hoy no se hace ninguna llamada al LLM para esta regla.

**Visto automático y manual.** "Visto" despeja el ámbar de `para_revisar` (y cualquier pregunta cuyo momento coincida con la marca vista) al instante. Se considera visto un pane cuando:

- **Automático (`source = tmux`):** hay una finalización `finished_at` y se cumple alguna de estas dos condiciones: (a) el pane está activo (`pane_active` y `window_active`), la sesión tiene clientes adjuntos (`session_attached > 0`) y la última actividad de un cliente (`client_activity`, de `list-clients`) es posterior a `finished_at`; o (b) el pane está en `typing` (sección "Tú escribiendo"). En ese momento se guarda la marca `(pane_key, finished_at)` en `tmux_seen` y se registra como vista.
- **Manual (`source = web`):** desde la página se pulsa "marcar visto" en el popover (o "marcar todo visto" en la ventana), que llama a `POST /api/tmux/seen`. El servicio marca el `finished_at` actual de cada pane indicado; si un pane no tiene finalización o ya estaba visto, no se marca. La marca se guarda en `tmux_seen` y el ámbar se limpia inmediatamente. **Abrir el popover de un pane cuya atención es `para_revisar` también cuenta como visto:** la página manda `POST /api/tmux/seen` con `{"keys": [key]}` una vez por apertura y refresca.

Una marca de `tmux_seen` sólo vale para la finalización con ese `finished_at` (se compara con tolerancia de 1e-6); si el pane termina otra vez más tarde, la marca vieja no lo cubre. Las marcas se podan a los dos días; las ventanas silenciadas no afectan el visto.

**"Tú escribiendo".** La detección sale de la caja de entrada de la captura con colores (`capture-pane -e`):

- **Claude:** se mira sólo la **última** línea que empieza con `❯` (aunque tenga espacios o un borde `│`); las líneas `❯` anteriores son prompts ya enviados y no son la caja. Se corta la sugerencia gris (`ESC[2m`), se quitan los espacios no separables y los bordes; `screen.typed_text` devuelve el texto escrito real de esa línea.
- **OpenCode:** se busca el borde inferior `╹▀…` y el bloque de líneas `┃` inmediatamente superior; la última línea del bloque es el estado agente · modelo (no es entrada) y las anteriores son la caja. Se descartan los tramos atenuados o grises (placeholder) según los códigos SGR (dim `2`, gris `90`, grises 236–250 o truecolor casi gris), se quitan `┃` y los espacios no separables, y se unen las líneas con salto de línea.

El colector guarda sólo `input_hash = SHA-1(typed_text)` en el pane (en memoria; nunca el texto) y `screen.normalize` borra el texto de la caja dejando solo `❯`/`┃` (sección 2), sin marcador. En cada barrido:

- La **primera vez** que se ve un pane (`prev_input_hash` nulo) **no cuenta como typing** aunque ya haya texto en la caja; se guarda el hash como referencia.
- Si el hash no vacío **cambia** respecto del barrido anterior, `typing = True` y `typing_changed_at = now`; cada cambio reinicia el reloj.
- Si sigue escribiendo y el hash no cambia durante `typing_idle` segundos, `typing = False`. Si la caja queda vacía, `typing = False` en el acto y se borra el timestamp. Si no hay cambio de texto entre barridos, no se considera typing nuevo.
- Con `typing`, el motivo visible es `tú escribiendo` (pisa el motivo normal). Cuenta como **visto** si había una finalización `finished_at` pendiente: se marca `seen_current` y se guarda la marca automática en `tmux_seen` (`source = tmux`), así que el ámbar de `para_revisar` se apaga. **No pone verde** ni actividad `trabajando`: los cambios de la caja no son cambio de pantalla (`screen_changed = hash_changed and not input_changed`) y no actualizan `last_activity_at` ni `last_progress_at`; si no había otra señal, el pane sigue `quieto`.
- Al dejar de escribir vuelve el estado normal del Modelo B; la marca de visto queda guardada.

`typing` viaja en `/api/tmux` (`pane.typing`) y en `now` de `/api/tmux/activity` (con `text = "tú escribiendo"`); la página muestra los panes typing arriba en "Ahora" y un chip `✍️ escribiendo` en su tarjeta. El tracker conserva además `last_typing_at` (último barrido con typing) e `input_sent_at` (cuando la caja pasa de tener texto a vaciarse); el detector de indicaciones los usa para decidir el origen (`tuya`/`automática`) y el respaldo por caja (sección 11). El servicio le pasa a `/api/tmux/activity` la atención en vivo de cada pane (las vistas guardadas en `tmux.db` no la tienen): así un pane que escribe aparece en `now` aunque su pantalla no cambie, primero en la lista. Con el filtro de atención (`attention=1`), `now` muestra los panes que te necesitan o están para revisar, y también los que escriben, como presencia.

**Color combinado.** El color deseado (`desired`) se decide así, en orden:

1. Atención `te_necesita` → `rojo`.
2. Si no, actividad `trabajando` → `verde`.
3. Si no, atención `para_revisar` → `ámbar` (`ambar`).
4. Si no → `gris`.

**Histéresis.** El color mostrado puede no ser el deseado de inmediato:

- En el primer barrido de un pane, el mostrado es el deseado.
- Un cambio deseado a `rojo` o `verde` se aplica al instante.
- Un cambio deseado a `ámbar` o `gris` (desde otro color) espera: se anota como pendiente y se aplica sólo si se mantiene durante `color_entry` segundos; si el deseado cambia antes, el pendiente se reinicia.
- Un "visto" manual que deja el color deseado en `gris` (`seen_current` verdadero con deseado `gris`) se aplica al instante, sin esperar la histéresis.
- Si el deseado vuelve a coincidir con el mostrado, se cancela cualquier pendiente.

**Parámetros en barridos con piso.** El tracker se arma una vez en el servicio con `Params.for_sweep(s)`, donde `s` es `[tmux] local_interval` (por defecto **5 s**). Los umbrales tienen piso y crecen con el intervalo del barrido:

| Parámetro | Fórmula | Valor con `s = 5` (por defecto) | Qué controla |
|---|---|---|---|
| `sweep_s` | `s` | 5 s | Intervalo usado como referencia |
| `green_exit` | `max(24 * s, 120)` | 120 s (2 min) | Cuánto dura `trabajando` desde la última señal de actividad |
| `color_entry` | `max(2 * s, 10)` | 10 s | Histéresis para entrar/salir de `ámbar` o `gris` |
| `stuck` | `max(120 * s, 600)` | 600 s (10 min) | Sin progreso antes de `te_necesita: trabado` |
| `error_red` | `max(120 * s, 600)` | 600 s (10 min) | Cuánto dura `te_necesita: error al final` |
| `review_expires` | `review_expires_minutes * 60` | 3 600 s (1 h) | Cuánto dura un `para_revisar` sin marcar visto |
| `typing_idle` | `max(3 * s, 15)` | 15 s | Sin cambios en la caja para dejar de estar `tú escribiendo` |

### El color de la ventana y los contadores

- En `/api/tmux`, el color de actividad de una ventana (`activity`, y su alias `light`) es `verde` si algún pane está `trabajando`, si no `ámbar` si algún pane está `para_revisar`, si no `gris`. No es el viejo "peor color": la atención va aparte en `needs` (panes con `te_necesita`) y `review` (panes con `para_revisar`). `dots` es la lista de colores combinados de los panes en orden de índice.
- `counts` trae los contadores del Modelo B —`te_necesita`, `para_revisar`, `trabajando`, `quietos`— y además conserva los viejos `rojo`, `ambar`, `verde`, `gris` por compatibilidad. `quietos` suma actividad `quieto` y `muerto`.
- `mool tmux status` imprime por ventana la actividad y los distintivos `🔴 needs` / `🟡 review`, y por pane los dos ejes; al final imprime los cuatro contadores del Modelo B.
- En la herramienta MCP con `only_attention=true`, se quedan sólo los panes de color `rojo` o `ámbar`, se podan ventanas y sesiones vacías y se recalculan los contadores de color de los panes restantes.

Fuente: `hub/tmux/attention.py` (`Params.for_sweep`, `AttentionTracker.update`, `AttentionTracker._shown_light`, `AttentionTracker._wants_review`, `AttentionTracker.restore_reviews`, `AttentionTracker.pending_reviews`, `_finished_matches`, `ROLE_AUTO`, `ROLE_SUPERVISED`, `ROLE_SILENT`, `ORIGIN_YOURS`, `ORIGIN_AUTOMATIC`, `last_typing_at`, `input_sent_at`), `hub/tmux/question.py` (`classify`, `last_paragraph`, `_tail_block`, `QuestionRules`, `registry_rules`, `STRONG`, `WEAK`), `hub/tmux/screen.py` (`typed_text`, `normalize`), `hub/tmux/collector.py` (`_input_hash`), `hub/tmux/agents.py` (`last_agent_turns`), `hub/tmux/service.py` (`EVENT_TIMES_TTL`, `TmuxService.__init__`, `TmuxService._refresh_questions`, `TmuxService._update_attention_locked`, `TmuxService._indication_origin`, `TmuxService._collect_typing_events_locked`, `TmuxService._record_phrase_event`, `TmuxService._collect_indication_events_locked`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`, `TmuxService._apply_sweep`), `hub/tmux/model.py` (`api_document`, `PaneView.light`, `PaneRaw.role`), `hub/tmux/store.py` (`tmux_seen`, `tmux_review`, `tmux_muted`, `mark_seen`, `load_seen`, `save_reviews`, `load_reviews`, `set_muted`, `load_muted`), `hub/tmux/collector.py` (`parse_client_activity`), `hub/dashboard/static/tmux.html` (`openPane`), `hub/cli.py` (`cmd_tmux_status`), `hub/mcp_server.py` (`_get_tmux_overview`).

## 6. "Cambió hace X"

En cada barrido, `fingerprint` calcula para cada pane una huella con **SHA-1** sobre la captura ya normalizada (sin colores ni sugerencia gris), después de pasar por `_normalized_screen`, que ignora el ruido que cambia solo:

- quita el carácter de spinner al principio de una línea (deja la sangría);
- reemplaza los relojes (`HH:MM` o `HH:MM:SS`) por `<time>`;
- reemplaza los contadores de tokens (`123 tokens`, `1.2k tokens`) y los contadores con flecha (`↓ 123`) por `<tokens>`;
- reemplaza las duraciones (`12s`, `1m 30s`, `2h`) por `<dur>`;
- reemplaza los porcentajes (`34%`) por `<pct>`.

El resultado (hexadecimal de SHA-1) se guarda como `content_hash`.

Para cada pane (`<host>/<pane_id>`) se recuerda la última huella y el último momento de cambio (`changed_at`):

- **Primera vez que se ve el pane** (no estaba en el barrido anterior, o el proceso arrancó): `changed_at = 0`, así que `changed_ago_s` queda **nulo** (desconocido). No se toma de `window_activity`.
- **La huella cambió** respecto del barrido anterior: `changed_at = now`.
- **La huella es igual**: se conserva el `changed_at` anterior.

Si un pane desaparece en un barrido, se olvida: si vuelve a aparecer, se trata como primera vez. La API expone `changed_ago_s` como los segundos enteros desde `changed_at` hasta `now` (nunca negativo; si `changed_at` es 0, queda nulo). También expone `unchanged_since_s`: los segundos enteros desde que el daemon vio por primera vez la pantalla actual sin cambios (la referencia `since` del tracker, sólo en memoria; nulo sin datos). En la vista la tarjeta muestra "cambió hace X" cuando existe `changed_ago_s`, "sin cambios hace ≥ X" a partir de `unchanged_since_s` cuando es nulo, y omite el chip cuando no hay ninguno de los dos; el popover muestra "Cambió" o "Sin cambios" según el caso.

**Por qué un reloj o un spinner ya no reinician el contador:** la huella se calcula sobre la captura normalizada, y `_normalized_screen` tapa spinners, relojes, contadores, duraciones y porcentajes antes del SHA-1; esas variaciones ya no cambian el hash ni reinician `changed_at` ni los umbrales de la sección 5. Cualquier otro cambio de texto sí lo hace.

**Última actividad de una ventana:** en `api_document`, para cada ventana se miran los panes con `changed_ago_s` no nulo y se elige el de menor `changed_ago_s` (el cambio más reciente). Se publica como `last_activity`: `{key, command, changed_ago_s, phrase}`, con la frase de ese pane. Si ningún pane tiene `changed_ago_s`, queda en `null`.

Fuente: `hub/tmux/signals.py` (`_normalized_screen`, `fingerprint`, `SignalTracker.update`), `hub/tmux/model.py` (`_age`, `api_document`), `hub/tmux/service.py` (`TmuxService._apply_sweep`).

## 7. Cómo se arma el texto que va a Qwen

Antes de mandar una pantalla a un LLM se limpia, se redacta (se tapan secretos) y se corta por la cola. Para un pane privado no se arma contexto ni se hace ningún pedido.

### Captura, limpieza y tope de caracteres

El texto de partida es la captura normalizada (sección 2; en memoria). Esa captura no tiene nada de la caja de entrada: `screen.normalize` borra el texto (deja solo `❯`/`┃`, sin marcador); `typed_text` se usa sólo para el hash `input_hash` de la detección de "tú escribiendo". El orden es:

1. **Limpiar** (`clean`):
   - borra los caracteres de borde `│┃┆┊║╎╏▕▏` en cualquier lugar;
   - reemplaza **3 o más espacios seguidos** por **2** espacios y quita espacios al final de cada línea;
   - descarta las líneas que, sacando espacios, están formadas sólo por caracteres de adorno (`─━═▀▄█■⬝╭╮╰╯┌┐└┘├┤┬┴┼╹╻`) o espacios;
   - junta varias líneas vacías seguidas en una y quita las vacías del principio y del final.
2. **Redactar** el texto limpio (patrones más abajo en esta sección).
3. **Cortar por la cola**: si `max_chars` es menor o igual a 0, el cuerpo queda vacío; si el texto supera `max_chars` (por defecto **6000** caracteres), se queda con los últimos `max_chars` caracteres (`texto[-max_chars:]`).
4. **Últimos mensajes de la sesión del agente** (opcional, ver abajo):
   - `last_messages` lee `~/.moolmesh/events.db` en modo sólo lectura. Si el archivo no existe o `max_chars` (el de agente, `agent_max_chars`, por defecto **3000**) es menor o igual a 0, devuelve vacío.
   - Busca los eventos de esa sesión (`WHERE e.session_id = ? ORDER BY e.id DESC`), toma `full_text` si existe o si no `summary`, salta los vacíos, los va acumulando hasta que el total llega a `max_chars` y los une en orden cronológico (invierte la lista) con saltos de línea. Se queda con los últimos `max_chars` caracteres.
   - Ese texto se redacta también y se le aplica su propio tope por la cola (`agent_max_chars`; si es menor o igual a 0 queda vacío).
   - Si había texto de agente, se agrega la línea separadora `--- últimos mensajes de la sesión ---` y el bloque del agente.
5. Se unen las partes (cuerpo de pantalla y, si corresponde, separador + agente) con saltos de línea y se **redacta otra vez** el resultado completo.

### De dónde salen los últimos mensajes del agente

El bloque de mensajes se lee de `~/.moolmesh/events.db` para la sesión que esté mapeada al pane, sea cual sea el proveedor del agente (no sólo Claude).

- **Claude:** el mapeo es exacto, por el registro propio de Claude Code en `~/.claude/sessions/*.json` (sólo los `.json`; nunca los archivos `.key` que están al lado). Se acepta un archivo sólo si es un objeto JSON, tiene un campo `tmux` de texto con un punto, y la parte después del último punto es un id de pane que empieza con `%`. Se toma `sessionId`, `name` y `status`, y `updatedAt` para desempatar: si dos archivos apuntan al mismo pane, gana el `updatedAt` más nuevo (los valores que no se pueden convertir a número cuentan como 0). Queda con confianza `exacto`.
- **Resto de los proveedores:** el mapeo es **probable**: se busca una sesión del mismo proveedor (reconocido por el comando del pane o por sus procesos hijos) que haya trabajado en la misma carpeta o en el mismo árbol del proyecto y que tenga actividad reciente. Si hay varias sesiones o varios panes en la misma carpeta, se desempata por cercanía en el tiempo entre el último cambio de pantalla del pane y los eventos de cada sesión; si sigue siendo ambiguo, ese pane no se mapea. Queda con confianza `probable`.
- Este mapeo se hace en el barrido local; los panes remotos no tienen agente mapeado (su agente queda en nulo). Los mensajes de agente sólo se leen para el host local, cuando el pane tiene un agente mapeado y el pane no es privado según la lista de privacidad de la vista (sección 7).

**Cómo se busca, en detalle**:

- Candidatos: una sola consulta por vez a `events.db` (solo lectura), que filtra primero por fecha (los últimos **7 días**) y agrupa por proveedor, sesión y carpeta, quedándose con el evento más nuevo de cada una. El emparejamiento con los panes se hace después, en memoria.
- Una sesión sirve para un pane si es del mismo proveedor y su carpeta es la misma que la del pane, o una carpeta de arriba o de abajo **dentro del mismo repositorio git**. Si hay varias, gana la de evento más reciente.
- Empate (dos o más panes del mismo proveedor en la misma carpeta): se compara cuándo cambió la pantalla de cada pane con los eventos de cada sesión; se acepta la pareja si están a **120 segundos** o menos y sin repetir sesión. Si aun así no se puede decidir, **ese pane no se mapea** (mejor sin sesión que con la equivocada).
- Caché: el mapeo "probable" se recalcula como mucho **cada 60 segundos**, o antes si a un pane le cambia el comando o la carpeta. La hora del último evento de cada sesión (Claude incluido) se actualiza como mucho **cada 15 segundos**, con una sola consulta para todas.
- En hosts remotos **no se mapea ninguna sesión**, tampoco Claude: el registro de Claude y `events.db` son de esta máquina. Los agentes remotos se ven con su categoría y su frase, sin enlace a sesión.

Fuente: `hub/tmux/agents.py` (`map_other_agents`, `last_event_times`, `_ACTIVITY_WINDOW`, `_CORRELATION_WINDOW`), `hub/tmux/service.py` (`PROBABLE_TTL`, `EVENT_TIMES_TTL`, `_refresh_event_times`).

### Redacción: qué se tapa

`redact(text)` reemplaza con el texto exacto `[REDACTADO]` todo lo que coincide con estos patrones, en este orden:

1. **Claves privadas completas**: bloques que empiezan con `-----BEGIN ... PRIVATE KEY-----` y terminan con `-----END ... PRIVATE KEY-----` (o hasta el final del texto si no hay cierre).
2. **JWT**: textos que empiezan con `eyJ` y tienen tres partes separadas por puntos (`eyJ....`), siempre que no estén pegados a otra palabra o guion.
3. **Tokens de proveedores**: `sk-` seguido de 16 o más letras, números, `_` o `-`; `ghp_`, `gho_`, `ghu_`, `ghs_` o `ghr_` seguido de 20 o más letras o números; `github_pat_` seguido de 20 o más letras, números o `_`; `xox[abprs]-` seguido de 10 o más letras, números o `-`; `AKIA` seguido de 16 mayúsculas o números.
4. **Bearer**: la palabra `Bearer` (sin distinguir mayúsculas) con espacio y un texto de 8 o más caracteres sin espacios; se conserva `Bearer ` y se tapa el resto.
5. **Líneas de variables de entorno**: al principio de una línea, con espacios opcionales, `export` opcional, un nombre de variable que contiene `KEY`, `TOKEN`, `SECRET`, `PASSWORD` o `PASS` (sin distinguir mayúsculas), un `=` o `:` y un valor; se conserva el nombre y el separador y se tapa el valor.
6. **Cadenas largas**: textos de 32 o más caracteres formados por letras, números, `+`, `/`, `=`, `_` o `-`, siempre que tengan al menos una letra y al menos un dígito. No se tapan si empiezan con `/`, `.` o `~`.

### Privacidad: denylist y `hide_project_names`

- **Lista de privacidad (`[tmux] privacy`)**: la lista que usa la vista `/tmux` depende de `privacy`:
  - `shared` (por defecto) usa la denylist compartida, `denylist_file` (por defecto `~/.moolmesh/privacy-denylist.txt`);
  - `own` usa `privacy_terms` (strings en línea; las entradas vacías se ignoran) más `privacy_file` (por defecto `~/.moolmesh/tmux-privacy-denylist.txt`);
  - `off` no usa lista: no se oculta nada en la vista.
  Un archivo de lista se lee línea por línea: se quitan espacios, se ignoran las líneas vacías y las que empiezan con `#` (comentario) (un archivo ausente es una lista vacía). Un pane es **privado** si su ruta actual (`path`) coincide, sin distinguir mayúsculas, con algún término de la lista activa. `[tmux] privacy_match` elige cómo:
  - `substring` (por defecto): el término aparece en cualquier parte de la ruta (la comparación histórica; no cambia nada).
  - `segment`: el término tiene que ser igual a un segmento ENTERO de la ruta separado por `/` (sin distinguir mayúsculas; se ignoran espacios al principio y al fin del término). Por ejemplo `/home/u/dev/acme` coincide con `acme`, mientras que `/home/u/dev/acme-tools` no. Un término que contiene `/` nunca coincide con un solo segmento. Hoy sólo se compara `path`: el título y el comando del pane no se comparan, así que `segment` se aplica sólo a segmentos de la ruta.
  `segment` conviene cuando un término corto o común (un nombre de proyecto o de carpeta de usuario) aparece también dentro de otros nombres de carpeta y dejaría todos los panes privados. Un valor inválido avisa y cae a `substring`.
  - Si es privado: `project` queda vacío, se agrega el motivo `oculto por privacidad` y `private` queda en 1. En el refresco de frases no se llama al LLM ni se arma contexto: se guarda una **frase programática solo con metadatos** (`private_phrase`), sin nada de la pantalla:
    - el nombre es `Claude` si el pane está mapeado a una sesión de Claude, si no el comando;
    - si está ACTIVO: `<nombre> trabajando hace N min (contenido oculto por privacidad)`;
    - si está quieto y se conoce su último tramo activo: `<nombre> trabajó N min, quieto hace M min (contenido oculto por privacidad)`;
    - si no: `<nombre> quieto hace M min (contenido oculto por privacidad)` (minutos enteros, mínimo 1; M se cuenta desde el último cambio de pantalla);
    - si es una sesión de agente local mapeada, se agrega ` · X mensajes, Y herramientas`: conteos de esa sesión en `events.db` (solo lectura), nunca texto.
  La ubicación del pane privado queda vacía. `/api/tmux/pane` responde sólo `{key, private: true}`, sin líneas.
  - **Lo que llega al LLM sigue la misma lista.** Para las frases de `/tmux` la lista activa decide tanto la pantalla como los mensajes de sesión leídos de `events.db`: con `shared` se excluye la denylist compartida; con `own` decide la lista propia (`privacy_terms` + `privacy_file`); con `off` no se excluye nada en la vista, así que la pantalla y los mensajes de sesión de proyectos de la denylist compartida también van al LLM configurado (los secretos se siguen redactando, sección "Redacción"). Para un pane no privado se leen los últimos mensajes de un agente local mapeado; uno privado los omite.
  - **El resumen MCP mantiene la lista compartida sea cual sea el modo.** `get_tmux_overview` vuelve a aplicar la `denylist_file` compartida a la foto guardada (sección 11) con el mismo modo `privacy_match`: esos panes salen privados (sin frase, proyecto y ubicación vacíos) y sus ventanas pierden el resumen guardado. El resto de MoolMesh no cambia.
  - Lo que la lista no cambia: el estado y el color programáticos, y los metadatos que sí se guardan en `tmux.db` (`path`, `title`, `command`, etc.). Tampoco impide que el pane aparezca en la lista.
- **`hide_project_names`**: está en la sección `[workspace]` de la configuración (no en `[tmux]`) y por defecto es `false`. Si está en `true`:
  - `masked_label` devuelve `hidden:` seguido de los primeros 16 caracteres hexadecimales de un SHA-256 del nombre (si no está vacío); se usa para el proyecto, el nombre/label de la ventana y la ubicación.
  - La `mute_key` servida de una ventana pasa a ser `host:sesión:#<sha1(window_name)[:10]>` (estable y sin el nombre real); las operaciones de escritura (`seen`, `mute`, `order`) aceptan esa clave servida y la resuelven a la clave real interna.
  - `mask_visible_names(texto, nombres, true)` reemplaza, sin distinguir mayúsculas y sólo como palabra completa, cada nombre real conocido de ventana y carpeta por su alias `hidden:<hash>` en los textos visibles de la API, la vista y el panel en vivo: `phrase`, `detail`, `reason`, `reasons`, resumen de ventana (`summary`), `summary_bullets`, `summary_full`, `summary_error`, `highlights` (`role_label`, `phrase`), `phrase_error`, eventos `frase`/`escribiendo`/`estado` y sus textos; las etiquetas y ventanas del panel usan el alias. Un pane privado ya tiene proyecto vacío y textos `oculto por privacidad`.
  - En lo que se manda a Qwen, los nombres de ventana y carpeta se reemplazan por su alias en la ubicación del resumen de señales (`proyecto hidden:…` / `carpeta hidden:…`), en el nombre de ventana del pedido de resumen y en las frases de los panes que se resumen (`_summarize` y `_record_phrase_event`); el contexto de pantalla no lleva nada de la caja de entrada (ni texto ni marcador) y la API key nunca se guarda. El `role_label` es metadato local: nunca va al LLM; el servicio sólo lo antepone (enmascarado y redactado) a las viñetas. Todos los campos del resumen (`text`, `bullets`, `full_text`, `error`) y `highlights` también pasan por `redact()`.
  - No se enmascaran `path`, `title` ni `command` en la base (`path` y `title` no salen en la API; `command` se sirve tal cual).
- **Qué no se manda nunca al LLM**: la captura cruda completa (sólo va la cola limpia, redactada y con tope); nada de un pane privado según la lista de la vista (no hay pedido; con `privacy = "off"` no hay panes privados en la vista, así que su pantalla y sus mensajes de sesión van al LLM configurado, igual redactados); mensajes de una sesión de agente remota o no mapeada (sólo se leen sesiones locales mapeadas); la clave de la API; secretos sin redactar (todo texto de pantalla y de agente pasa por `redact` antes de salir). El resumen de señales que acompaña al pedido incluye `categoría`, `comando`, `estado`, `luz`, `motivos` y `ubicación`; no incluye `path`, `title` ni `project`.
- **La clave del LLM**: se lee en cada llamada con `resolve_key(server)`: si `key_env` está configurado, se usa el valor de esa variable de entorno (recortado, si no está vacío); si no, `read_key(key_file, key_var)` la lee de un archivo con formato `.env` (líneas `NOMBRE=valor`, `#` comenta, `export` opcional, comillas simples o dobles alrededor del valor, gana la última aparición). Si no hay variable ni valor en el archivo, el pedido sale sin `Authorization`. Nunca se guarda en `config.toml` ni en `tmux.db`, ni se imprime en logs o errores.

Fuente: `hub/tmux/context.py` (`clean`, `build`, `tail_lines`, `AGENT_SECTION`), `hub/tmux/screen.py` (`normalize`, `typed_text`), `hub/tmux/collector.py` (`_input_hash`), `hub/tmux/model.py` (`mask_visible_names`, `served_window_key`), `hub/tmux/redact.py` (`redact`, `_PRIVATE_KEY_RE`, `_JWT_RE`, `_PROVIDER_KEY_RE`, `_BEARER_RE`, `_ENV_LINE_RE`, `_LONG_TOKEN_RE`, `REDACTED`), `hub/tmux/agents.py` (`load_claude_sessions`, `map_other_agents`, `provider_of`, `last_messages`, `session_counts`), `hub/tmux/signals.py` (`is_private`, `privacy_match_mode`, `privacy_report`, `load_denylist`, `SignalTracker._evaluate`), `hub/config.py` (`masked_label`, `tmux_privacy`, `tmux_privacy_terms`, `tmux_privacy_file`, `tmux_privacy_match`, `TMUX_PRIVACY_MATCHES`), `hub/tmux/llm.py` (`read_key`, `resolve_key`, `LLMServer`), `hub/tmux/service.py` (`view_privacy_terms`, `TmuxService.refresh_phrases`, `private_phrase`, `TmuxService._apply_sweep`, `TmuxService.pane_tail`, `TmuxService._warn_cloud_servers`), `hub/mcp_server.py` (`_get_tmux_overview`, `_apply_shared_tmux_privacy`), `hub/cli.py` (`cmd_tmux_privacy_check`).

## 8. El prompt literal

Los prompts y las plantillas de mensaje de usuario de abajo son literales y quedan en español: son el texto exacto que se manda a Qwen. El prompt ya no pide `semaforo`: el LLM no propone color.

### Prompt de sistema de la frase por pane

```text
Recibís la pantalla de un pane de tmux. Respondé SOLO un objeto JSON con la forma {"frase": "...", "detalle": "...", "categoria": "..."}, sin texto adicional ni bloque de código. La frase y el detalle van en español; respetá el formato y el tope de caracteres de la pista. La frase dice el dato concreto más importante del momento, nunca una frase genérica como "monitorea el sistema". El detalle resume los datos concretos que se ven: números, nombres de tests, último comando. No copies secretos, claves, tokens ni rutas largas. El campo opcional "categoria" es tu corrección de la categoría programática si la ves mal; debe ser una de: agente, monitor_sistema, monitor_flujo, servidor, shell_ejecutando, shell_inactiva, editor, ssh, otro; omitilo si está bien. Ejemplos: "CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python", "4 roles: 1 activo, 3 quietos", "claude completó 3 pasos y espera permiso".
```

### Prompt de sistema del resumen por ventana

```text
Recibís las frases de los panes de una ventana de tmux. Respondé SOLO un objeto JSON con la forma {"resumen": "...", "vinetas": [{"pane": 0, "texto": "..."}], "completo": "..."}, sin texto adicional ni bloque de código. "resumen" es una línea en español de como máximo 120 caracteres que resuma qué está pasando en la ventana. "vinetas" tiene una entrada por pane relevante, como máximo 4, con "pane" igual al número de pane de la lista y "texto" en español de como máximo 160 caracteres. "completo" es un texto en español más largo, de hasta 400 caracteres. No inventes datos ni copies secretos, claves, tokens ni rutas largas. Usá solo hechos que estén en las frases: no especules sobre causas, motivos ni intenciones, y no uses expresiones como 'lo que sugiere', 'probablemente', 'parece que', 'posiblemente' ni similares.
```

### Mensaje de usuario y validación

Para la **frase por pane**, el mensaje de usuario es:

```text
Categoría: <cat>. Formato: <pista>
Señales: <resumen>

Pantalla del pane:
<contexto>
```

La categoría (`cat`) es una de las nueve de la sección 4; si llegara desconocida se usa `otro`. La pista (`KIND_HINTS`) y el tope de la frase (`CATEGORY_LIMITS`) dependen de la categoría:

| Categoría | Pista (literal) | Tope de la frase |
|---|---|---|
| `agente` | oración de hasta 120 caracteres con la tarea y el último paso; detalle completo | 120 caracteres |
| `monitor_sistema` | una línea de datos de hasta 80 caracteres, sin verbos, p. ej. CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python | 80 caracteres |
| `monitor_flujo` | una línea corta de hasta 60 caracteres con el resumen de lo que reporta, p. ej. 4 roles: 1 activo, 3 quietos | 60 caracteres |
| `servidor` | hasta 80 caracteres: arriba/caído + último evento o error | 80 caracteres |
| `shell_ejecutando` | hasta 100 caracteres: el comando y su avance o resultado | 100 caracteres |
| `shell_inactiva` | frase programática shell · ubicación (no la responde el LLM) | 60 caracteres |
| `editor` | hasta 60 caracteres, compacta | 60 caracteres |
| `ssh` | hasta 60 caracteres, compacta | 60 caracteres |
| `otro` | hasta 60 caracteres, compacta | 60 caracteres |

Las shells inactivas (`shell_inactiva`) no hacen pedido al LLM: su frase se arma en el servicio como `shell · <ubicación>` (o `shell` si no hay ubicación). El `detalle` no tiene tope por categoría: se corta a **300 caracteres**.

El `<resumen>` se arma exactamente así (con coma y espacio entre motivos):

```text
categoría=<category> comando=<command> estado=<state> luz=<light> motivos=<motivos separados por ", "> ubicación=<location>
```

`<light>` es el color combinado del tracker de atención (sección 5). El `<contexto>` es lo que devuelve `context.build` (sección 7): nunca contiene nada de la caja de entrada (ni texto ni marcador), porque `screen.normalize` borra ese texto y deja solo `❯`/`┃`. Con `hide_project_names`, los nombres de ventana y carpeta en el resumen de señales y en el resumen de ventana van con su alias `hidden:<hash>`.

Validación de la respuesta de la frase:

- Se hacen hasta **2 intentos** (`range(2)`): si la respuesta no sirve, se vuelve a pedir.
- Se busca el primer objeto JSON válido: se prueba desde cada aparición de `{` con el decodificador JSON de Python y se acepta el primero que sea un objeto (un `dict`, datos con llaves). Si no hay ninguno, el intento es inválido.
- Del objeto se exige **`frase`**: de tipo texto y no vacía después de quitar espacios. Si falta o no cumple, el intento es inválido. Ya no se exige `semaforo` ni ningún otro campo.
- `motivo` es opcional (el prompt ya no lo pide; queda por compatibilidad, por defecto `""`); si no es texto, se convierte a texto; se le quitan espacios al costado. No se usa para el color ni para el motivo visible del pane.
- `detalle` es opcional (por defecto `""`): datos concretos para el detalle del pane; si no es texto se convierte; se corta a **300 caracteres**.
- `categoria` es opcional: si es texto, se pasa a minúsculas y se le quitan espacios; sólo se acepta si es una de las nueve categorías válidas (si no, queda vacía). Es la corrección programática que se guarda en `llm_category` (sección 4).
- La frase se **corta** al tope de su categoría (tabla de arriba, entre 60 y 120 caracteres); no se rechaza una frase más larga, se recorta.
- **La salida también se redacta**: frase, detalle y motivo pasan por `redact()` antes de guardarse, por si el modelo copió un secreto.
- Si los 2 intentos fallan, devuelve una frase vacía con error `respuesta inválida del LLM`. Si el cliente no consigue ningún servidor, lanza `LLMUnavailable` (el planificador lo convierte en frase vacía con el texto del error).

Para el **resumen por ventana**, el mensaje de usuario es:

```text
Ventana: <window_name>
- pane 0: <frase 1>
- pane 1: <frase 2>
```

Se usan las frases no vacías de los panes de la ventana (el número es la posición del pane en la lista de la ventana, así que las frases vacías conservan su lugar); si no hay ninguna, no se llama al LLM y se devuelve error `sin frases de pane`. El resumen de ventana es un solo pedido JSON que debe devolver `resumen` (la línea corta), `vinetas` (hasta 4 objetos con `pane` y `texto`) y `completo` (el texto más largo). El `role_label` no va al LLM.

Validación del resumen:

- Se parsea el primer objeto JSON igual que en la frase. Debe ser un dict con `resumen` y `completo` textos no vacíos y `vinetas` una lista de objetos `{pane: int, texto: str}`; `pane` debe ser un índice de un pane cuya frase se envió, y `texto` no vacío. Cualquier entrada mal formada, una lista vacía cuando había frases o un JSON inválido hace inválida toda la respuesta (no hay reintento para el resumen).
- `resumen` se redacta y se **corta por palabra a 120 caracteres** (nunca a mitad de palabra; una sola palabra de más de 120 se corta a lo bruto).
- Sobreviven hasta **4** viñetas (las entradas válidas de más se ignoran, los índices de pane repetidos se saltean); cada `texto` se redacta y se corta por palabra a **160 caracteres**.
- `completo` se redacta y se corta por palabra a **400 caracteres**.
- Si queda inválido, `summary_for_window` devuelve una frase vacía con error `respuesta inválida del LLM`; el servicio usa entonces el respaldo determinista (sección 9). El servicio antepone a cada viñeta el `role_label` de su pane (enmascarado y redactado) como `<role_label>: <texto>` y nunca lo manda al modelo.

El cliente LLM manda siempre `max_tokens` **200** (valor por defecto de `complete`), `temperature` **0.2** y `stream` en `false`. Agrega `chat_template_kwargs: {"enable_thinking": false}` (un campo propio de vLLM) sólo a los servidores **locales** por defecto; un servidor de nube no lo recibe salvo con `thinking_kwargs = true` (sección 9). El endpoint es la URL del servidor sin `/` final seguida de `/chat/completions`.

Fuente: `hub/tmux/llm.py` (`SYSTEM_PANE`, `SYSTEM_SUMMARY`, `CATEGORY_LIMITS`, `KIND_HINTS`, `_llm_category`, `phrase_for_pane`, `_first_json_object`, `_validated_phrase`, `_validated_summary`, `summary_for_window`, `QwenClient.complete`), `hub/tmux/summary.py` (`cut_words`, `fallback_summary`, `state_label`, `SUMMARY_LIMIT`, `SUMMARY_BULLET_LIMIT`, `SUMMARY_MAX_BULLETS`, `SUMMARY_FULL_LIMIT`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService._maybe_regenerate_summaries`, `TmuxService.refresh_phrases`).

## 9. El escalonado de pedidos a Qwen

### Servidores y orden (failover)

Los servidores salen de `[[tmux.llm_servers]]`, en el orden de la configuración. Cada uno tiene `name`, `url`, `model`, `key_file`, `key_var`, `key_env`, y opcionalmente `timeout` (segundos, número positivo), `max_concurrent` (entero positivo), `local` (booleano), `headers` (tabla de cabeceras fijas), `session_header` + `session_prefix` (cabecera por conversación) y `thinking_kwargs` (booleano). `QwenClient.complete` recorre los servidores en ese orden y prueba el primero; si falla, pasa al siguiente (failover):

- **Clave:** en cada intento `resolve_key(server)` lee la clave: primero `key_env` (esa variable de entorno, recortada, si no está vacía), después `key_file` + `key_var` (sección 7). Si hay clave, manda `Authorization: Bearer <clave>`.
- **Concurrencia:** `max_concurrent` del servidor si está fijado; si no, `[tmux] max_per_server` (por defecto **2**); se controla con un contador de lugares por servidor en el cliente. También el planificador limita sus trabajos de frases a `max_per_server × cantidad de servidores`.
- **Timeout:** `timeout` del servidor si está fijado y es positivo; si no, el valor por defecto del cliente de **120 segundos**.
- **Clasificación local/nube:** un servidor es local cuando tiene `local = true`, o cuando el host de su URL es `localhost`, `*.localhost`, `*.local`, `*.ts.net`, una IP de loopback o privada, o está dentro de `127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, `169.254.0.0/16`, `::1/128`, `fc00::/7`, `fe80::/10`. Todo lo demás es **nube**. `local = false` no pisa una URL que parece local; usar `local = true` para marcar explícitamente como local un host privado.
- **Aviso de nube (opt-in):** un servidor en la nube recibe contenido redactado de los panes **fuera de esta máquina**, lo que contradice el default zero-cloud de MoolMesh. Es opt-in: al arrancar el servicio, `_warn_cloud_servers` registra una línea por servidor de nube: `[tmux] el servidor LLM <name> no es local: se le manda contenido redactado de los panes fuera de esta máquina (opt-in)`. Cuando `[tmux] privacy` no es `shared` (`own` u `off`), también registra una segunda línea por servidor de nube: `[tmux] privacy = <mode>: la pantalla y los mensajes de sesión de los proyectos de la denylist compartida también van a <name>` — la pantalla y los mensajes de sesión de los proyectos de la denylist compartida también van a ese servidor (igual redactados). En el estado `llm` de `/api/tmux`, cada servidor lleva `cloud: true` cuando no es local (`false` si lo es), junto con `name`, `ok`, `inflight` y `last_error`.
- **Cabeceras fijas (`headers`):** `headers = { "X-Nombre" = "valor" }` agrega esas cabeceras a cada pedido a ese servidor. **Nunca son secretos**: un nombre que parece una credencial (`Authorization`, `Proxy-Authorization`, `Cookie`, o que contiene `key`, `token`, `secret`, `auth`, `passw`, `passcode`, `passphrase`, `credential`, `cookie`, `bearer`, `signature`, `csrf`, `xsrf` o `session`, o que tiene un segmento `sig`, `pass`, `jwt` o `private` entre `-`, `_` o `.`; `private-network`, como en `X-Private-Network-Access`, se permite) se descarta con un aviso — la clave sale sólo de `key_env`/`key_file`/`key_var`. También se descartan los nombres que MoolMesh pone por su cuenta (`Content-Type`, `User-Agent`, `Host`, `Content-Length`…), cualquier nombre inválido y cualquier valor que no sea texto, tenga un carácter que no sea ASCII visible, espacio o tab (nada de caracteres de control, tildes ni `€`) o tenga más de 512 caracteres. Una entrada inválida sólo pierde esa cabecera (aviso `[tmux] llm_servers.headers.<nombre> (…) inválido`), nunca el servidor entero.
- **Cabecera por conversación (`session_header`, `session_prefix`):** algunos proveedores exigen un id estable por conversación (para ruteo y caché de prompts). Con `session_header = "<nombre de cabecera>"` cada pedido lleva esa cabecera con `session_prefix` (vacío por defecto; letras, dígitos y `_.:-`, hasta 32) seguido de los primeros **32** caracteres hex de `SHA-256(sal + clave de conversación)`. La clave de conversación es la **ventana** (host, sesión e id de ventana) para el resumen de ventana y el **pane** (host e id de pane) para la frase por pane; de la máquina sale sólo el hash, nunca un nombre de host, sesión, ventana o pane. La misma ventana o pane recibe siempre el mismo valor (también entre reinicios), distintas reciben valores distintos, y nunca es aleatorio por pedido. La sal son 32 bytes aleatorios creados una sola vez en `~/.moolmesh/llm-session-salt` (exactamente 64 caracteres hex en minúscula, permisos **0600**, que se restauran a 0600 al leerla) la primera vez que se usa un servidor con `session_header`, publicada de forma atómica para que los procesos concurrentes compartan una sola sal; nunca se registra en el log. Un archivo vacío o mal formado se regenera. Borrarla rota todos los ids. Si ese directorio no se puede escribir, se usa una sal en memoria con un único aviso y los ids cambian en cada reinicio. `session_header` se valida igual que `headers` (un nombre con pinta de credencial se rechaza; sólo el `session_header` configurado puede contener `session`).
- **`chat_template_kwargs` (`thinking_kwargs`):** `chat_template_kwargs: {"enable_thinking": false}` apaga el "pensamiento" de los modelos tipo Qwen en vLLM, y otros proveedores pueden rechazarlo. Por defecto va **sólo a servidores locales** (misma clasificación de arriba, `local = true` incluido); `thinking_kwargs = true` lo fuerza para ese servidor y `thinking_kwargs = false` lo suprime. Un modelo de razonamiento que responde con `content` vacío y sólo `reasoning_content` es una falla (`respuesta inválida`) y el pedido pasa al siguiente servidor.
- Por cada intento: espera un lugar, suma 1 a los pedidos en vuelo, registra el intento para la tasa por minuto, lee la clave en ese momento y hace un `POST` a `<url sin / final>/chat/completions` con el timeout del servidor. Si hay clave, manda `Authorization: Bearer <clave>`.
- Se considera falla: error de red, timeout, respuesta con código distinto de **200**, JSON inválido, o contenido vacío o que no sea texto. Se anota el estado del servidor (`ok` falso y `last_error` con el motivo: `timeout`, `error de red`, `HTTP <código>`, `JSON inválido`, `respuesta inválida`) y se sigue con el próximo servidor. Cada servidor recibe **un** intento por pedido (sin bucle de reintentos).
- **Errores HTTP legibles:** ante un código distinto de 200, `last_error` es `HTTP <código>` más, cuando el cuerpo es un error JSON (`{"error": {"code"|"type": …, "message": …}}` o `{"error": "<código>"}`), su código y un mensaje cortado a **100** caracteres, por ejemplo `HTTP 429 rate limit`, `HTTP 403 ip_not_allowed (IP no permitida)` o `HTTP 400 invalid_request_error: missing header …`. Un cuerpo de texto plano nunca se repite, y la clave, los valores `Bearer …` y las cadenas largas con pinta de token se enmascaran como `***`.
- **`Retry-After`:** un **429** o **503** con cabecera `Retry-After` (segundos, tope **900**) pone ese servidor en espera: hasta entonces los pedidos lo saltean (motivo `en espera (Retry-After)`) y van al siguiente; su `last_error` conserva el motivo del 429/503.
- Si ninguno responde, se lanza `LLMUnavailable` con los motivos juntados (`servidor: motivo; ...`).
- `requests_per_min` cuenta los intentos hechos en los últimos **60 segundos** en todos los servidores (no sólo los exitosos). El estado que ve la API por servidor es `name`, `ok`, `inflight`, `last_error` y `cloud`.

### Ejemplos de servidores (locales y nube)

Cualquier endpoint compatible con OpenAI sirve; estas son entradas `[[tmux.llm_servers]]` para copiar y elegir (dejar sólo las que se usen). Los servidores locales no necesitan clave; los de nube la leen del entorno con `key_env` (nunca escribir la clave en el archivo).

```toml
# Local: Ollama
[[tmux.llm_servers]]
name = "ollama"
url = "http://localhost:11434/v1"
model = "qwen2.5:14b"

# Local: LM Studio
[[tmux.llm_servers]]
name = "lmstudio"
url = "http://localhost:1234/v1"
model = "local-model"

# Local: vLLM
[[tmux.llm_servers]]
name = "vllm"
url = "http://localhost:8000/v1"
model = "served-model"

# Nube (opt-in): OpenAI
[[tmux.llm_servers]]
name = "openai"
url = "https://api.openai.com/v1"
model = "gpt-4o-mini"
key_env = "OPENAI_API_KEY"

# Nube (opt-in): OpenRouter
[[tmux.llm_servers]]
name = "openrouter"
url = "https://openrouter.ai/api/v1"
model = "openai/gpt-4o-mini"
key_env = "OPENROUTER_API_KEY"

# Nube (opt-in): OpenCode Go (exige una cabecera de sesión por conversación)
[[tmux.llm_servers]]
name = "opencode-go"
url = "https://opencode.ai/inference/go/openai/v1"
model = "<id-de-modelo-de-tu-plan>"
key_env = "OPENCODE_API_KEY"
session_header = "x-opencode-session"
session_prefix = "ses_"
# sin thinking_kwargs: un servidor de nube no recibe chat_template_kwargs
```

Los campos opcionales permiten ajustar un servidor, por ejemplo `timeout = 30`, `max_concurrent = 4`, `local = true`, `headers = { "X-Client" = "moolmesh" }` o `thinking_kwargs = false`.

Para un proveedor de nube, usar una **cuenta de servicio / clave de API** dedicada con **lista de IPs permitidas**, **fecha de vencimiento** y **tope de gasto**, así una clave filtrada queda acotada y un `403 ip_not_allowed` avisa que el pedido salió de otro lado. OpenCode Go en particular es un plan pensado para agentes de código: el observador tmux manda muchos pedidos chicos, así que para volumen alto conviene un endpoint de pago por uso. Sin entradas en `[[tmux.llm_servers]]` la vista funciona sin LLM y usa sólo frases programáticas.

### Qué panes se piden y cada cuánto según su color

El hilo de frases corre cada **5.0 segundos** (espera fija entre vueltas). En cada vuelta:

- Si no hay servidores LLM configurados, no hace pedidos de frase, pero igual corre el refresco determinista de resúmenes de ventana (`_maybe_regenerate_summaries`, sección 9) sin cargar el módulo LLM.
- Arma la lista de candidatos con todos los panes que tienen señales. Para cada uno guarda: `key`, su color actual (`sig.light`, ya combinado por el tracker de atención de la sección 5), su `content_hash`, la última frase guardada (si hay) y si es "rojo nuevo" (`sig.light == rojo` y no hay frase previa o la frase previa no tenía `light == rojo`).
- `Scheduler.due` decide si toca pedir:
  - si no hay frase previa: **sí** (siempre);
  - si el `content_hash` de la frase previa es igual al actual: **no** (nunca se vuelve a pedir la misma pantalla);
  - si el hash cambió: **sí**, sólo si pasó el intervalo mínimo desde `generated_at` de la última frase, según el color combinado actual:

| Color actual | Intervalo mínimo |
|---|---|
| rojo | **20 segundos** |
| ámbar (`ambar`) | **60 segundos** |
| verde | **60 segundos** |
| gris | **300 segundos** (5 minutos) |

- Orden de prioridad del plan: primero los rojos nuevos (prioridad 0), después cualquier pane que no sea gris (prioridad 1), después los grises (prioridad 2). Dentro de la misma prioridad, primero la frase más vieja (`generated_at` menor; una frase inexistente cuenta como 0 y va antes).
- Antes de ejecutar se filtra la lista: si un pane tiene un reintento anotado para más adelante, no se incluye; y si su ventana está silenciada, tampoco. Las ventanas silenciadas son las claves de `[tmux] muted` más las de `tmux_muted` (sección 11); sus panes **nunca** llegan al LLM, ni para la frase ni para el resumen de ventana. La cantidad de panes que quedan en el plan se publica como `queue` en el estado del LLM.
- **Cuándo no se vuelve a pedir al LLM**: cuando la ventana está silenciada; cuando no cambió el `content_hash`; cuando todavía no pasó el intervalo de su color; cuando está en espera de reintento por una falla reciente; cuando es un pane privado (se resuelve localmente con la frase programática de privacidad de la sección 7, sin armar contexto) o cuando es un `shell_inactiva` (se resuelve localmente con `shell · <ubicación>`, también sin LLM).

### Cómo se ejecuta cada pedido y qué pasa si falla

- Cada candidato es un trabajo en su propio hilo. Antes de ejecutarlo se duerme un tiempo aleatorio entre 0 y **2.0 segundos** (jitter, para no salir todos juntos).
- Para un pane no privado que no sea `shell_inactiva`: si es local y tiene agente mapeado se leen sus últimos mensajes; se arma el contexto (sección 7) y el resumen de señales; se llama a `phrase_for_pane`; al resultado se le pone `content_hash` igual al hash de las señales de ese momento. El texto de la frase se corta al tope de su categoría (sección 8) y su categoría corregida se guarda según la sección 4. El color del pane no viene del LLM.
- Excepciones: si el planificador atrapa `LLMUnavailable`, arma una frase vacía con ese error; si atrapa cualquier otra excepción, registra el error en el log y arma una frase vacía con el texto de la excepción. Si lo que devuelve no es una frase, la reemplaza por error `respuesta inválida del LLM`.
- Con los resultados:
  - Si la frase viene con `error` y sin texto, se anota un reintento para ese pane a partir de `now + 60.0` segundos (`RETRY_AFTER`, fijo en el código). Si no, se limpia ese reintento.
  - Si la frase viene con error y sin texto pero había una frase anterior, se **conserva** la anterior (su texto, motivo, antigüedad, servidor y hash) y sólo se le guarda el `error` nuevo.
  - Se guarda la frase en `phrases` y en memoria.

### El resumen por ventana (v2) y su respaldo sin LLM

Cada ventana guarda tres textos y metadatos, persistidos en `summaries` (clave `<host>/<session>/<window_id>`) con las columnas aditivas de la sección 3:

- `summary` (`text`): la línea corta de hasta **120** caracteres, cortada **por palabra** (nunca queda a mitad de palabra). Su contrato no cambia.
- `summary_bullets[]` (`bullets_json`): hasta **4** viñetas, cada una de hasta **160** caracteres. Una por pane relevante, encabezada por `<role_label>: ` cuando ese pane tiene una etiqueta `@rol`; la etiqueta se enmascara y redacta como el resto y nunca va al LLM.
- `summary_full` (`full_text`): el texto más largo, de hasta **400** caracteres.
- `summary_updated_at` es `generated_at`: el momento del snapshot de frases y luces con el que se armó el resumen (tomado antes de la llamada al LLM, no cuando termina); `summary_age_s` y `summary_error` (el `error` guardado, o `null` si está vacío) se derivan de ahí.
- `summary_revision` (`revision`) empieza en `1` en la primera regeneración de la ventana (las filas migradas de versiones anteriores empiezan en `0`) y sube de a uno en cada regeneración.
- `summary_pane_ids[]` (`pane_ids_json`) lista las claves de pane cubiertas por el resumen, en orden de índice de tmux: los panes con frase no vacía enviados al LLM, o todos los panes de la ventana cuando el respaldo determinista lo armó con las señales.
- `summary_pending` se calcula en cada lectura de `/api/tmux` con el registro propio del servicio: `true` cuando todavía no hay resumen y la ventana tiene panes, cuando la ventana está sucia (un cambio real del texto de la frase, el detalle o la luz de un pane que el resumen todavía no incluye, también uno que llegó mientras corría una llamada), cuando su regeneración está en curso o cuando su último intento con el LLM falló; `false` si no. Una frase de pane regenerada con el mismo texto y detalle no es un cambio y no la deja pendiente. (`api_document` llamado sin ese registro — `mool tmux --json` y la herramienta MCP `get_tmux_overview`, que leen `tmux.db` sin el servicio corriendo — lo estima con las marcas de tiempo de frases y luces. Esa estimación es conservadora: por ejemplo, una frase de pane regenerada con el mismo texto y detalle puede dejar `summary_pending` en `true` hasta que se regenere el resumen, aunque no haya habido un cambio real; sólo `/api/tmux` del servicio usa el registro exacto.)
- `highlights[]` se calcula de forma determinista en **cada** lectura, sin LLM y sin persistir: un objeto por pane con `key`, `pane_id`, `tmux_id`, `light`, `role_label`, `phrase` y `phrase_age_s`, ordenados por severidad de luz (`rojo`, `ambar`, `verde`, `gris`) y después por índice de pane. Tanto `phrase` como `role_label` ya vienen enmascarados y redactados.

**Cuándo se regenera el resumen.** Una ventana queda sucia cuando un pane de esa ventana cambia el texto de su frase, su detalle o su luz (el servicio compara texto/detalle guardados y sigue los cambios de luz del tracker de atención). `_maybe_regenerate_summaries` corre al final de cada pasada de `refresh_phrases` — también cuando no tocaba ninguna frase y también sin cliente LLM — y saltea las ventanas silenciadas:

- **Debounce:** como mucho una regeneración por ventana cada `tmux_summary_debounce_s` (por defecto **15** s), contados desde su última regeneración (`generated_at` del resumen guardado, respetado también tras reiniciar). El primer cambio cuando se cumplió el enfriamiento (o cuando la ventana nunca se resumió) regenera de inmediato; los cambios que llegan dentro de esa ventana de 15 s quedan pendientes y se juntan en la próxima regeneración permitida, así que varias novedades en 15 s producen una sola regeneración.
- **Topes globales:** `tmux_summary_max_concurrent` (por defecto **2**) limita cuántas regeneraciones de resumen corren a la vez entre ventanas, y `tmux_summary_max_per_minute` (por defecto **12**) limita el total en una ventana móvil de 60 s. Cada pasada lanza como mucho la capacidad libre (`max_concurrent` menos las regeneraciones todavía en curso) y lo que queda del presupuesto por minuto, empezando por el cambio más viejo; las demás ventanas sucias esperan, sucias y pendientes, a una pasada posterior (cada 5 s). Una ventana en curso nunca se lanza dos veces. En el loop del servicio las regeneraciones corren en hilos de fondo y `refresh_phrases` no las espera, así que un LLM lento o colgado nunca demora las frases de los panes; una llamada directa a `refresh_phrases` fuera del loop (tests, uso puntual) espera las que lanzó. Los pedidos siguen pasando por `QwenClient.complete`, que mantiene sus semáforos por servidor (sección 9).

**La llamada al LLM y su validación.** `_summarize` llama una vez a `summary_for_window` con el nombre de la ventana y las frases por pane (marcadas con su índice de pane; las frases vacías conservan su lugar). El modelo devuelve un solo objeto JSON con `resumen`, `vinetas` y `completo`, validado como se describe en la sección 8; `resumen` pasa a `summary`, hasta 4 `vinetas` pasan a las viñetas (el servicio les antepone el `role_label` del pane) y `completo` pasa a `summary_full`.

**Cuando el LLM falla.** Si el LLM falla (`LLMUnavailable`) o responde JSON inválido o vacío y la ventana ya tiene un resumen bueno, ese resumen se **conserva** (mismo texto, viñetas, `summary_full`, `summary_updated_at` y `summary_revision`) y sólo se fija `summary_error`; sin un resumen bueno se guarda el respaldo determinista de abajo, con su error. En los dos casos la ventana queda `summary_pending` y tiene **un** reintento automático pasado el intervalo de debounce; si también falla, espera al próximo cambio real (sin tormenta de reintentos). Una regeneración exitosa limpia el error.

**Respaldo determinista.** Se usa cuando no hay cliente LLM (sin cargar el módulo LLM), cuando el LLM falla (`LLMUnavailable`) o la respuesta es JSON inválido o vacía y no hay un resumen bueno para conservar, o cuando no hay frases de panes:
- `fallback_summary` arma el texto corto con las señales de los panes de la ventana:
  - Para cada pane toma su par `(state, light)`. El texto de cada parte sale del color si es válido: rojo → `pide permiso`, ámbar → `espera instrucción`, verde → `trabajando`, gris → `inactivo`. Si el color no fuera válido, usa el estado: ESPERA → `pide permiso`, ACTIVO → `trabajando`, ERROR → `con error`, MUERTO → `muerto`, TRABADO → `trabado`, QUIETO → `inactivo`; si tampoco, `activo`.
  - Cuenta cuántos panes hay de cada etiqueta y las ordena: primero `pide permiso`, `con error`, `trabado`, `muerto`, `espera instrucción`, `trabajando`, `inactivo`; después el resto por orden alfabético.
  - El texto es `<N> pane: <conteo> <etiqueta>, ...` (si N es 1 dice `1 pane`, si no `N panes`). Si no hay panes, `sin panes`.
- Las viñetas de respaldo eligen hasta 4 panes ordenados por severidad de luz y después por índice de pane; cada una usa su frase (o la etiqueta de luz/estado), se encabeza con su `role_label` si existe y se enmascara, redacta y corta por palabra a 160 caracteres. `summary_full` une las frases/etiquetas de todos los panes de la ventana (enmascarado, redactado y cortado por palabra a 400 caracteres).
- El resumen de respaldo se guarda con la hora del snapshot (`generated_at = now`, tomada antes de armar el prompt) y sin servidor. `summary_error` conserva `sin frases de pane` cuando había cliente configurado pero ningún pane tenía frase, el texto de la excepción ante `LLMUnavailable`/falla, `respuesta inválida del LLM` ante JSON inválido, y es `null` cuando no había cliente LLM.

Fuente: `hub/tmux/llm.py` (`QwenClient.complete`, `QwenClient.status`, `QwenClient.requests_per_min`, `LLMServer`, `resolve_key`, `read_key`, `server_is_local`, `_host_is_local`, `summary_for_window`, `_validated_summary`), `hub/llm_servers.py` (`clean_headers`, `header_looks_secret`, `clean_session_header`, `clean_session_prefix`, `request_headers`, `session_value`, `load_or_create_salt`, `send_thinking_kwargs`, `http_error_reason`, `retry_after_seconds`, `parse_llm_servers`), `hub/tmux/summary.py` (`cut_words`, `fallback_summary`, `state_label`, `SUMMARY_LIMIT`, `SUMMARY_BULLET_LIMIT`, `SUMMARY_MAX_BULLETS`, `SUMMARY_FULL_LIMIT`), `hub/tmux/service.py` (`TmuxService._warn_cloud_servers`, `TmuxService.start`, `TmuxService._maybe_regenerate_summaries`, `TmuxService._regenerate_summary`, `TmuxService.summary_pending_windows`, `TmuxService._summarize`, `TmuxService._fallback_bullets`, `TmuxService._fallback_full`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.due`, `Scheduler.plan`, `Scheduler.run`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `TmuxService._llm_job`, `TmuxService._resolve_category`, `TmuxService._phrases_loop`, `TmuxService.muted_keys`), `hub/tmux/attention.py` (`AttentionTracker.update`).

## 10. Parámetros configurables

### Sección `[tmux]` de `config.toml`

| Clave | Valor por defecto | Qué hace |
|---|---|---|
| `enabled` | `false` | Enciende el observador dentro del daemon/dashboard. Si es `false`, el dashboard no arma el servicio de tmux ni publica sus rutas. No es requisito para `mool tmux status` ni `mool tmux serve`. |
| `hosts` | `[]` | Alias SSH de hosts remotos. Cada uno corre su barrido con `remote_interval`. |
| `local_interval` | `5.0` | Segundos entre barridos locales. |
| `remote_interval` | `15.0` | Segundos entre barridos de cada host remoto. |
| `capture_lines` | `300` | Líneas que se piden hacia atrás en `capture-pane` (`-S -<líneas>`). |
| `max_chars` | `6000` | Tope de caracteres del texto de pantalla que se manda al LLM (se queda la cola). |
| `agent_max_chars` | `3000` | Tope de caracteres de los últimos mensajes de la sesión del agente (y de su bloque en el contexto). |
| `max_per_server` | `2` | Máximo de pedidos simultáneos a cada servidor LLM. |
| `history_days` | `7` | Días que se guarda el historial de estados/colores y los eventos de `tmux_feed`. |
| `feed_hours` | `24` | Horas de historial que muestra el panel en vivo y devuelve `/api/tmux/activity` sin `before` ni `since` (con tope de `history_days * 24`; si se pasa, se avisa y se recorta). |
| `review_expires_minutes` | `60` | Minutos que dura un `para_revisar` (y una revisión pendiente restaurada de `tmux_review`) antes de dejar de pedir revisión. |
| `summary_debounce_s` | `15.0` | Segundos mínimos entre dos regeneraciones del resumen de la misma ventana (debounce/cooldown); los cambios dentro del intervalo quedan pendientes y se juntan en la próxima regeneración. |
| `summary_max_concurrent` | `2` | Máximo global de regeneraciones de resumen simultáneas entre ventanas (además de los semáforos por servidor del cliente LLM). |
| `summary_max_per_minute` | `12` | Máximo global de regeneraciones de resumen en una ventana móvil de 60 segundos. |
| `denylist_file` | `"~/.moolmesh/privacy-denylist.txt"` | Denylist compartida: archivo con un término de privacidad por línea. La usa `privacy = "shared"` (por defecto) y siempre el MCP `get_tmux_overview`. |
| `privacy` | `"shared"` | Qué oculta la vista `/tmux` y excluye del LLM: `shared` (la `denylist_file` compartida), `own` (`privacy_terms` + `privacy_file`) u `off` (nada). Los valores inválidos avisan y usan `shared`. Ver sección 7; el resumen MCP mantiene la lista compartida. |
| `privacy_terms` | `[]` | Términos adicionales para `privacy = "own"` (lista de strings; las entradas vacías se ignoran). `shared` y `off` lo ignoran. |
| `privacy_file` | `"~/.moolmesh/tmux-privacy-denylist.txt"` | Archivo con un término de privacidad por línea para `privacy = "own"` (mismo formato que `denylist_file`). `shared` y `off` lo ignoran. |
| `privacy_match` | `"substring"` | Cómo compara la lista de privacidad con la ruta del pane: `substring` (en cualquier parte de la ruta, el valor histórico por defecto) o `segment` (un segmento ENTERO de la ruta separado por `/`; ver sección 7). Los valores inválidos avisan y usan `substring`. El resumen MCP aplica la lista compartida con el mismo modo. |
| `dashboard_url` | `""` | Base para el enlace del agente en `/api/tmux`: se arma `<base>/?session=<session_id>`. Con vacío queda `/?session=<session_id>`. |
| `ssh_options` | `[]` | Argumentos extra de `ssh`, insertados antes del host (por ejemplo `["-p", "<puerto>"]`). |
| `muted` | `[]` | Lista de claves de ventana silenciadas `"host:sesión:ventana"` (la misma `mute_key` de la API). Se suman a las silenciadas desde la página en `tmux_muted`; las ventanas silenciadas nunca van al LLM y no aparecen en el panel en vivo. |
| `llm_servers` | `[]` | Lista de servidores LLM en `[[tmux.llm_servers]]`, en orden de failover. Cada entrada tiene `name`, `url`, `model`, `key_file`, `key_var` y `key_env` (todos texto), más opcionales `timeout` (número positivo de segundos), `max_concurrent` (entero positivo), `local` (booleano), `headers` (tabla de cabeceras de texto, nunca secretos), `session_header` y `session_prefix` (texto) y `thinking_kwargs` (booleano; omitido = sólo los servidores locales reciben `chat_template_kwargs`). Un valor opcional inválido se descarta con un aviso y el servidor queda. Sin entradas no hay LLM. La clasificación local/nube y el aviso de nube están en la sección 9. |

Validación: si un valor es inválido (tipo equivocado, número menor o igual a 0, etc.) se registra un aviso y se usa el valor por defecto. `privacy` acepta sólo `shared`, `own` u `off` (cualquier otro valor avisa y usa `shared`); `privacy_match` acepta sólo `substring` o `segment` (el valor configurado se recorta y pasa a minúsculas antes de validar, así que `SEGMENT` o ` segment ` se aceptan como `segment` sin aviso; cualquier otro valor avisa y usa `substring`); un `privacy_terms` o `privacy_file` mal formado avisa y usa el valor por defecto. Si `feed_hours` supera `history_days * 24`, se avisa y se recorta a `history_days * 24`. Si una entrada de `llm_servers` está mal formada (incluido un `timeout`, `max_concurrent` o `local` inválido), la lista entera queda vacía. Las claves por defecto no se escriben a `config.toml` si no cambian (la config sin tmux queda igual).

Fuera de `[tmux]`: `[workspace] hide_project_names` (por defecto `false`) enmascara el nombre de proyecto visible (sección 7).

### Constantes fijas en el código

- **Umbrales de estado** (`SignalTracker.__init__`): `stuck_after = 600` s (**10 min**), `silent_after = 600` s (**10 min**), `idle_agent_after = 7200` s (**120 min**, 2 h). `SignalTracker` calcula el estado base del pane (`ACTIVO`, `TRABADO`, `ESPERA`, `ERROR`, `QUIETO`, `MUERTO`); el tracker de atención de la sección 5 usa aparte sus propios parámetros.
- **Tracker de atención** (`Params.for_sweep(s, review_expires=...)`, con `s = local_interval`, por defecto 5 s): `green_exit = max(24*s, 120)` → **120** s; `color_entry = max(2*s, 10)` → **10** s; `stuck = max(120*s, 600)` → **600** s; `error_red = max(120*s, 600)` → **600** s; `review_expires = review_expires_minutes * 60` → **3 600** s (1 h) por defecto; `typing_idle = max(3*s, 15)` → **15** s. Los detalles y la regla A están en la sección 5.
- **Ventanas de texto para detectar señales** (`bottom`): últimas **15 líneas no vacías** para espera y actividad; últimas **6 líneas no vacías** para error de shell.
- **Registro de patrones**: defaults en `hub/tmux/patterns_default.toml`; archivo opcional del usuario en `~/.moolmesh/tmux-patterns.toml`; los comandos, process args y patrones por agente, `[general]`, `[shell]`, `[question]` y `[categories]` se describen en la sección 4. `[categories] shells` por defecto es `bash`, `zsh`, `sh`, `fish`, `dash`; los comandos de agente por defecto están en la tabla de la sección 4.
- **Pregunta para el usuario** (`question.py`): sólo el último párrafo (+ el anterior cuando el último es una lista de opciones); `min_options = 2`; texto del último mensaje recortado a **2 000** caracteres; resultado cacheado **15 s** (`EVENT_TIMES_TTL`, también se recalcula si cambia el conjunto de sesiones); hoy cuentan las preguntas fuertes y débiles (la confirmación con LLM queda pendiente).
- **Colores**: los cuatro valores de `light` son `rojo`, `ambar`, `verde` y `gris`; el documento de API usa `version` **1**. El color combinado y la histéresis se describen en la sección 5.
- **Intervalos mínimos por color** (`MIN_INTERVAL`): rojo **20** s, ámbar **60** s, verde **60** s, gris **300** s.
- **Ritmo del planificador y feed**: reintento tras error `RETRY_AFTER = 60.0` s; jitter por trabajo entre 0 y **2.0** s; el hilo de frases espera **5.0** s entre vueltas; la poda se intenta cada **3600** s; `prune` usa **86400** s por día. Un evento `frase` en `tmux_feed` se limita a uno cada `PHRASE_FEED_MIN_INTERVAL = 150.0` s por pane (comparando el texto normalizado: relojes `HH:MM` y espacios colapsados); un `escribiendo` se registra sólo en la transición de no escribir a escribir. Detector de indicaciones: `INDICATION_COLLAPSE_WINDOW = 10.0` s (colapso de indicaciones del mismo pane), `INDICATION_TYPING_WINDOW = 30.0` s (ventana para origen `tuya`), `INDICATION_FALLBACK_SWEEPS = 2` barridos para el respaldo por caja, `INDICATION_MATCH_WINDOW = 20.0` s para no duplicar una indicación ya vista en `events.db` y `INDICATION_TEXT_MAX = 80` caracteres de mensaje.
- **Cliente LLM** (`QwenClient`): timeout por defecto **120** s (lo pisa el `timeout` de cada servidor), `max_tokens` **200**, `temperature` **0.2**, `stream=False`, `chat_template_kwargs={"enable_thinking": False}` sólo para servidores locales salvo que `thinking_kwargs` diga otra cosa, id de sesión = `session_prefix` + **32** caracteres hex de un SHA-256 con sal, espera por `Retry-After` con tope de **900** s, ventana de `requests_per_min` de **60** s, endpoint `/chat/completions`. La concurrencia por servidor es `max_concurrent` si está fijado; si no, `max_per_server` (por defecto **2**); el límite de frases del planificador sigue siendo `max_per_server × servidores`. Hasta **2** intentos por frase en `phrase_for_pane`; una llamada de resumen no se reintenta dentro de la llamada, y una fallida tiene un único reintento automático pasado el intervalo de debounce (sección 9). El resumen se corta **por palabra** a **120** caracteres, cada viñeta a **160** (como mucho **4**) y `summary_full` a **400**; la frase, al tope de su categoría (`CATEGORY_LIMITS`: entre 60 y 120, ver sección 8); el detalle, a **300** caracteres. Los servidores de nube se detectan por URL o `local` y se avisan al arrancar (sección 9).
- **Resumen de ventana v2** (`hub.tmux.summary`, `hub/tmux/service.py`): `SUMMARY_LIMIT = 120`, `SUMMARY_BULLET_LIMIT = 160`, `SUMMARY_MAX_BULLETS = 4`, `SUMMARY_FULL_LIMIT = 400`; valores por defecto `summary_debounce_s = 15.0`, `summary_max_concurrent = 2`, `summary_max_per_minute = 12`. Una ventana queda sucia por cambio de frase/detalle/luz; como mucho una regeneración por ventana cada intervalo de debounce y sujeta a los dos topes globales (por pasada se lanza como mucho la capacidad libre de concurrencia, en hilos de fondo que el loop de frases no espera); los highlights se recalculan en cada lectura de la API.
- **Categorías y procesos**: debajo de cada pane se miran hasta **20** nombres de procesos (`_MAX_PROCS`); se guardan hasta **20** subtextos de `process_args`; se consideran intérpretes `bash`, `sh`, `zsh`, `python`, `python3`, `node`; `ps` local tiene timeout **10** s. Los límites de caracteres de frase y las listas de detección de categorías están en la sección 4 y en la tabla de la sección 8. El mapeo probable de agentes y sus cachés se detallan en la sección 7.
- **Panel en vivo** (`activity.py`): `NOW_ACTIVE_S = 60` s (cambio reciente), `NOW_MAX = 12` entradas en “Ahora”, `DEFAULT_FEED_HOURS = 24.0` h (configurable con `feed_hours`), `DEFAULT_HISTORY_DAYS = 7.0`, `DEFAULT_LIMIT = 100`, `MAX_LIMIT = 500`, `LABEL_WORDS = 6` palabras para el rótulo y `TYPING_TEXT = "tú escribiendo"`; el panel de la página sondea cada **5.0** s.
- **Colector**: timeout de `list-panes` local **10** s; timeout de cada `capture-pane` local **10** s; timeout total de `ssh` **20** s; `ConnectTimeout=5` y `BatchMode=yes`; el script remoto antepone `/opt/homebrew/bin:/usr/local/bin` al `PATH` y corre `ps -eo pid=,ppid=,comm=,args=` (marker `@@MOOL-PROCS@@`).
- **Limpieza y redacción**: espacios de **3** o más se vuelven **2**; la regla de cadenas largas empieza en **32** caracteres; `Bearer` exige **8** caracteres; tokens `sk-` **16**, `gh*_`/`github_pat_` **20**, `xox?-` **10**, `AKIA` **16**; sufijo de hash de proyecto `hidden:` + **16** caracteres hexadecimales; cola de `/api/tmux/pane` de **40** líneas.
- **Base**: permisos `0600`; historial y `tmux_feed` con retención por defecto en `history_days` (configurable; ver tabla); `tmux_seen` se poda a los **2 días**; `tmux_muted` y `tmux_order` no se podan; `tmux_review` guarda el conjunto pendiente de revisión (se reemplaza al cambiar, se restaura sólo mientras esté fresco). Las claves válidas de ventana tienen forma `host:sesión:ventana` (tres partes no vacías, sin espacios en host/sesión y sin empezar con `@` o `%`); con `hide_project_names` la superficie sirve `host:sesión:#<sha1(name)[:10]>` y las operaciones de escritura resuelven esa clave servida a la real.

Fuente: `hub/config.py` (`HubConfig`, `_tmux_positive_float`, `_tmux_positive_int`, `_tmux_str_list`, `_tmux_llm_servers`, `masked_label`, `tmux_feed_hours`, `tmux_review_expires_minutes`, `tmux_summary_debounce_s`, `tmux_summary_max_concurrent`, `tmux_summary_max_per_minute`), `hub/tmux/signals.py` (`SignalTracker.__init__`, `SignalTracker._evaluate`, `bottom`, `_normalized_screen`), `hub/tmux/patterns.py` (`load_patterns`, `Patterns.find_agent`, `Patterns.is_shell`, `DEFAULT_USER_PATH`), `hub/tmux/question.py` (`classify`, `registry_rules`, `QuestionRules`, `STRONG`, `WEAK`), `hub/tmux/attention.py` (`Params.for_sweep`, `AttentionTracker.restore_reviews`, `AttentionTracker.pending_reviews`), `hub/tmux/model.py` (`LIGHTS`, `api_document`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.__init__`, `Scheduler.due`, `Scheduler.run`), `hub/tmux/agents.py` (`user_messages_since`, `last_agent_turns`), `hub/tmux/service.py` (`RETRY_AFTER`, `PHRASE_FEED_MIN_INTERVAL`, `TYPING_FEED_TEXT`, `INDICATION_COLLAPSE_WINDOW`, `INDICATION_TYPING_WINDOW`, `INDICATION_FALLBACK_SWEEPS`, `INDICATION_MATCH_WINDOW`, `INDICATION_TEXT_MAX`, `EVENT_TIMES_TTL`, `TmuxService.__init__`, `TmuxService._refresh_questions`, `TmuxService._collect_indication_events_locked`, `TmuxService.refresh_phrases`, `TmuxService._phrases_loop`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`, `TmuxService.start`, `TmuxService._warn_cloud_servers`), `hub/tmux/http.py` (`MAX_WRITE_BODY`, `check_write_request`, `handle_write`), `hub/tmux/llm.py` (`LLMServer`, `QwenClient.__init__`, `QwenClient.complete`, `QwenClient.status`, `resolve_key`, `read_key`, `server_is_local`, `phrase_for_pane`, `_validated_phrase`, `_validated_summary`, `CATEGORY_LIMITS`), `hub/tmux/collector.py` (`LIST_FORMAT`, `parse_list_panes`, `collect_local`, `collect_remote`, `remote_script`, `descendant_procs`, `descendant_proc_args`, `_MAX_PROCS`, `_INTERPRETERS`, `_local_ps`), `hub/tmux/activity.py` (`activity_document`, `NOW_ACTIVE_S`, `NOW_MAX`, `DEFAULT_FEED_HOURS`, `DEFAULT_LIMIT`, `MAX_LIMIT`, `LABEL_WORDS`, `TYPING_TEXT`), `hub/tmux/context.py` (`clean`, `build`), `hub/tmux/redact.py` (`redact`), `hub/tmux/store.py` (`TmuxStore.__init__`, `save_reviews`, `load_reviews`, `save_indication_event`, `prune`), `hub/tmux/service.py` (`TmuxService.pane_tail`), `hub/dashboard/static/tmux.html` (`POLL_MS`), `hub/tmux/demo.py` (`DEMO_SESSION`, `create_demo`, `stop_demo`).

## 11. Dónde verlo

### La vista `/tmux`

El dashboard sirve `hub/dashboard/static/tmux.html` en `/tmux` cuando `[tmux] enabled = true`; si no está encendido, esa ruta y las de API responden 404. La página consume `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane` y hace `POST` a `/api/tmux/seen`, `/api/tmux/mute` y `/api/tmux/order`.

- **Orden propio de las pestañas:** cada tarjeta tiene una manija de arrastre (⠿) en el encabezado; solo la manija inicia el arrastre (pointer events: mouse y touch), con un hueco punteado donde va a caer y solo dentro de la misma sesión. Con la manija enfocada, ↑/↓ mueve una posición; también hay botones subir/bajar y 📌 "fijar arriba". El orden se guarda en el servidor (`POST /api/tmux/order`, tabla `tmux_order`), así es el mismo en todos los navegadores. Es solo visual: los números de tmux no cambian, los panes de cada tarjeta siguen por índice y el panel en vivo no se reordena. Una ventana nueva entra al final, por índice. "Volver al orden de tmux" aparece por sesión cuando hay orden propio (`custom_order`). Mientras se arrastra, el refresco automático no reordena la grilla.
- **Números de pestaña:** el encabezado de cada tarjeta muestra siempre `N · nombre` (también silenciada o colapsada); los panes, el panel en vivo y el popover usan `ventana.pane`.
- **Controles de vista — columnas y densidad:** una segunda fila de controles debajo de la barra de herramientas (`#view-controls`) tiene `Columnas: auto / 1 / 2 / 3 / 4 / 5` y `Densidad: cómoda / compacta / mínima`. `auto` es la disposición original (`repeat(auto-fill, minmax(360px, 1fr))`, una columna en pantallas chicas); `N` fija `repeat(N, minmax(0, 1fr))` en `.windows`. En pantallas angostas (≤ 600 px) sólo se ofrecen `auto`, `1` y `2`. Las columnas se guardan por navegador en dos claves de `localStorage`, `tmux:columns:desktop` (ancho > 600 px) y `tmux:columns:mobile` (ancho ≤ 600 px), las dos con `auto` por defecto, y al redimensionar se aplica la que corresponde al ancho actual. La densidad se guarda en `tmux:density` (por defecto `comoda`, la vista cómoda descrita acá); cambiarla conserva la posición del scroll y el sondeo de 5 segundos respeta la densidad elegida. `data-density` y `data-columns` se escriben en `<body>` (y en `#hosts`) para CSS y tests.
- **Modos de densidad:** **cómoda** es la vista por defecto descrita acá, sin cambios. **Compacta** muestra cada pane en una línea —punto de luz, `tmux_id`, proveedor (o comando/categoría), la frase recortada a seis palabras con `…` y su edad (`hace X`)— y un clic abre el mismo popover; el encabezado de la ventana (título, tira de puntos, botones) sigue igual pero más bajo, y el resumen y la última actividad comparten una sola línea. Los panes grises quietos de cada ventana se pliegan en `▸ n quietos` (singular `1 quieto`), que se despliega y pliega con un clic y no se persiste; los rojos, ámbar y verdes trabajando se ven siempre. **Mínima** muestra por ventana sólo el encabezado con su tira de puntos clickeable y los conteos de luces, sin panes; clic en un punto abre el popover de ese pane.

- **Contadores de arriba:** `te necesitan`, `para revisar`, `trabajando` y `quietos`, a partir de `counts`.
- **Tarjeta de ventana (pestaña):** etiqueta de color con `label`; punto de **actividad** (`activity`); distintivos `🔴 n` si `needs > 0` y `🟡 n` si `review > 0`; borde rojo **solo** cuando `needs > 0`; tira de puntos debajo del título con un punto por pane en orden (`dots`), cada punto con `title` = `tmux_id` del pane; botón **"marcar todo visto"** si `review > 0` (llama a `POST /api/tmux/seen` con `{"window": mute_key}`); y botón **🔕/🔔** para silenciar o reactivar la ventana (`POST /api/tmux/mute`).
- **Ventana silenciada:** queda colapsada (no se ve el cuerpo con resumen y panes) y atenuada, con su punto de actividad y su `🔴 n` si hay un permiso pendiente (silenciar nunca esconde un permiso). El botón pasa a 🔔 y un clic la reactiva.
- **Pane:** punto con el color combinado (`light`) y el motivo en palabras (`reason`). Si el pane tiene `@rol`, se muestra su rótulo como chip sobrio en la tarjeta (y como `Rol (@rol)` en el popover). Si el pane está `typing`, el motivo es `tú escribiendo` y la tarjeta muestra el chip **`✍️ escribiendo`** (en cualquier categoría). El popover muestra además el detalle, la cola redactada, la ubicación, el agente, la atención/actividad y, si `attention == "para_revisar"`, el botón **"marcar visto"** (`POST /api/tmux/seen` con `{"keys": [key]}`). Abrir el popover de un pane cuya atención es `para_revisar` cuenta como visto: `openPane` manda ese `POST` una vez por apertura y refresca el documento (sección 5).
- **Datos de la tarjeta y edades:** las tarjetas de agente muestran el proveedor en vez de una versión cruda: `agent.provider`, si no `provider`, si no `command`; una versión pura (`^\d+(\.\d+)+$`, por ejemplo `2.1.348`) pasa a `agente`, y los panes privados muestran `agente`. El chip de cambio dice `cambió hace X` a partir de `changed_ago_s` (o, si es nulo, `sin cambios hace ≥ X` a partir de `unchanged_since_s`) y se omite cuando no existe ninguno de los dos. Un chip punteado de tiempo en estado, a partir de `state_since_s`, muestra el rótulo actual y la edad (`rojo hace 12 min`, `para revisar hace 3 min`, `trabajando hace 2 min`); aparece solo en panes rojos, ámbar y trabajando (los quietos no lo llevan), y el chip de cambio se omite cuando las dos edades coinciden. El popover muestra una sola fila **Motivo** (los chips de motivos de señales y el texto de `reason` unidos con `·`) y `Cambió` o `Sin cambios` con las mismas edades.
- **Búsqueda:** el cuadro de búsqueda de la barra de herramientas (`#tmux-search`, placeholder `buscar (/)`) filtra la vista principal en forma local y no se guarda. Busca en proyecto, comando, frase y detalle (frase y detalle sólo si el pane no es privado), y en la etiqueta, el nombre y el índice de la ventana; ignora mayúsculas y acentos (NFD, sin diacríticos). Mientras hay texto muestra `N coincidencias`; se combina con los chips de categoría y con "solo lo que requiere atención", ocultando las ventanas y sesiones sin coincidencias en la vista por máquina y las tarjetas sin coincidencias en el tablero de atención.
- **Deep links:** `/tmux#pane=<clave codificada para URL>` abre el popover de ese pane apenas los datos lo tienen; abrir un pane escribe `#pane=<clave>` en la barra de direcciones (`history.replaceState`), cerrarlo quita el hash y `hashchange` mantiene el popover sincronizado. Las entradas del panel en vivo son enlaces `#pane=`. Si el pane todavía no está, la página espera al siguiente sondeo; una clave desconocida no hace nada.
- **Filtros de la vista principal:** los mismos chips de categoría (`agente`, `monitor del sistema`, `monitor de flujo`, `servidor`, `shell ejecutando`, `shell inactiva`, `editor`, `ssh`, `otro`) como filtro opcional, apagado por defecto (todo visible); se guardan sólo en el navegador (`localStorage`, clave `tmux:main-filters`). El filtro de máquina vive en el panel en vivo: su interruptor **aplicar también a la vista principal** (apagado por defecto) aplica sólo el filtro de máquinas ocultas/sólo esa a la vista principal (categorías y proyectos siguen independientes). La casilla "solo lo que requiere atención" sigue disponible y usa `tmux-only-attention`.
- **Selector de vista:** primer grupo de la fila de controles debajo de la barra (`#view-controls`, antes de Columnas y Densidad): `Vista: por máquina | atención`. La elección se guarda sólo en el navegador (`localStorage`, clave `tmux:view`; `hosts` es el default y mantiene la vista por host/sesión/ventana sin cambios; `attention` reemplaza `#hosts` por el tablero de atención). En móvil los botones tienen al menos 32 px de alto.
- **Tablero de atención:** reemplaza las tarjetas por host con cuatro columnas: **Te necesita (n)** (`attention == "te_necesita"`), **Para revisar (n)** (`para_revisar`), **Trabajando (n)** (`activity == "trabajando"` o luz verde sin atención) y **Quietos (n)** (el resto, plegado por defecto como resumen por máquina `abrev · n`; un clic despliega su lista compacta). Cada columna ordena lo más viejo primero por `state_since_s`. Las tarjetas muestran luz, abreviatura de máquina, `tmux_id`, proveedor, etiqueta de ventana, frase (dos líneas) y el chip de tiempo en estado; un clic abre el popover de siempre. Respeta los filtros de la vista principal: máquina (`hostVisibleForMain`), categorías y `#only-attn` (oculta Trabajando y Quietos); las ventanas silenciadas van a Quietos. La grilla tiene 4 columnas en escritorio, 2 entre 601 y 1023 px y 1 apilada en móvil. El panel en vivo no cambia y el sondeo de 5 s conserva el scroll.
- **Título y favicon:** `document.title` es `(n) Terminales` con `n = te_necesita + para_revisar` (sin paréntesis si es 0). El favicon se dibuja en un `canvas`: punto rojo si hay algún `te_necesita`, ámbar si sólo hay `para_revisar`, gris si no hay atención.

### Atajos de teclado

Las teclas se ignoran mientras se escribe en un input, textarea, select o campo editable, y cuando se mantiene Ctrl, Meta o Alt. `?` abre el diálogo de ayuda ("Atajos de teclado"), que lista estos atajos:

| Tecla | Acción |
|---|---|
| `n` / `p` | Siguiente / anterior pane rojo (atención `te_necesita`) |
| `a` | Siguiente pane ámbar (`para_revisar`) |
| `/` | Enfocar el cuadro de búsqueda |
| `0` | Mostrar todas las máquinas (limpia el filtro de máquinas ocultas/sólo esa) |
| `1`–`9` | Mostrar sólo la máquina N, en el orden de hosts de la página, también en la vista principal |
| `f` | Alternar "solo lo que requiere atención" (igual que la casilla) |
| `v` | Marcar visto el pane enfocado, o el pane del popover abierto |
| `Enter` | Abrir el popover del pane enfocado |
| `?` | Mostrar (o cerrar) la ayuda de atajos de teclado |
| `Escape` | Cerrar la ayuda o el popover |

Las filas de pane son enfocables (`tabindex="0"`, anillo de foco visible); `n`, `p` y `a` mueven el foco al siguiente pane que corresponde, lo desplazan a la vista (`scrollIntoView`) y lo resaltan como un clic del panel en vivo. La manija de arrastre de la ventana también responde a ↑/↓ (ver "Orden propio de las pestañas" arriba).

### El panel en vivo (la barra de la derecha)

- **Forma:** barra vertical fija a la derecha (`position: fixed`, `right: 0`, `top: 0`, `bottom: 0`), de **320 px** de ancho por defecto y alto completo; el borde izquierdo se arrastra para cambiar solo el ancho (pointer events, mínimo 220 px, máximo 50 % del viewport, se recuerda en `localStorage`, doble clic vuelve a 320 px), con scroll interno propio. El contenido de la página a la izquierda —nav, encabezado (con `Última actualización`), barra de herramientas (con el filtro de atención), controles de vista, leyenda, filtros de categoría, error del servidor y main— reserva a la derecha el ancho del panel (`--side-width`, o 28 px cuando está colapsado), así el panel fijo no los tapa. Tiene un botón para colapsarla a una franja de **28 px** con otro botón para abrir; el estado de colapsada se guarda en `localStorage` (`tmux:live-collapsed`). En pantallas angostas (**menos de 1024 px**, `max-width: 1023px`) se convierte en un cajón cerrado por defecto que se abre con el botón flotante **“En vivo”**, y todos esos bloques vuelven su margen derecho a 0.
- **Filtros plegables:** el bloque de filtros arriba del panel está plegado por defecto bajo `▸ Filtros (n activos)` (botón `#live-filters-toggle`, `aria-expanded`), y su estado se guarda en `localStorage` (`tmux:live-filters-open`). `n` cuenta los filtros que difieren de los valores por defecto: las dos categorías apagadas por defecto, máquinas y proyectos ocultos/sólo esos, el interruptor de aplicar a la vista principal, el interruptor de atención y los chips de indicaciones y frases apagados. **Ahora** y **Actividad** quedan visibles arriba; los chips de etiquetas de ventana van bajo `▸ ventanas (n)` y se muestran sólo a pedido (`liveWindowsOpen`, no se persiste).
- **Etiquetas de color por proyecto:** `labelColor(label)` es un hash FNV-1a de 32 bits estable sobre el texto de la etiqueta (offset `0x811c9dc5`, primo `16777619`, `Math.imul`) que elige un índice entre **12 colores curados** (`#0277BD`, `#5C6BC0`, `#7E57C2`, `#AB47BC`, `#D81B60`, `#EC407A`, `#29B6F6`, `#00ACC1`, `#4DB6AC`, `#8D6E63`, `#657633`, `#64748B`); evita los tonos del semáforo (rojo, ámbar, amarillo, verde). La etiqueta sigue el estilo de los chips de los panes: fondo tenue del color del proyecto (alfa 0,16), borde teñido del mismo color y texto en el color normal del tema, con contraste AA verificado para los 12 colores. El bloque `LABEL_PALETTE` y `labelColor` quedan comentados y reutilizables. La misma etiqueta tiene siempre el mismo color entre recargas y reinicios.
- **Entradas:** cada entrada del panel muestra, a la izquierda, `[host] [etiqueta] [punto] tmux_id · texto · hace X`, donde `[host]` son los primeros **4 caracteres** de la máquina en mayúsculas (distintivo `host-abbrev`, host completo en el `title`) y `[etiqueta]` es la etiqueta de color del proyecto. En "Ahora" el texto son las primeras **6 palabras** de la frase (o el comando si no hay frase) o `tú escribiendo` si el pane está typing; en "Actividad" depende de `kind`: `estado` (la transición), `frase` (el texto de la frase, con estilo algo más tenue: clase `side-entry-frase`, opacidad 0.82 y texto en color secundario), `escribiendo` (`✍️ tú escribiendo`) o `indicacion` (`📨 recibió indicación (tuya|automática): …`, con estilo propio y tenue: clase `side-entry-indicacion`, opacidad 0.76 y texto en color secundario). En un pane privado la etiqueta y el texto son `oculto por privacidad`; con `hide_project_names`, `label`, `window` y los textos visibles usan su alias `hidden:<hash>` (sección 7).
- **“Ahora” (arriba):** lista los panes en estado `ACTIVO`, los que cambiaron hace menos de **60 segundos** y los que están en `typing`, hasta **12** entradas. Campos del JSON: `key`, `host`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `changed_ago_s`, `text`, `typing`. En la página los panes con `typing` aparecen **arriba de todo** y con `text = "tú escribiendo"`; las ventanas silenciadas se excluyen.
- **“Actividad” (abajo):** historial de las últimas `feed_hours` horas (24 por defecto) que mezcla las filas de `history` (`kind = "estado"`) con los eventos de `tmux_feed` (`kind = "frase"`, `"escribiendo"` e `"indicacion"`), más nuevos primero, hasta `limit` entradas (100 por defecto, máximo 500). Campos: `ts`, `ago_s`, `key`, `host`, `kind`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `text`. La página agrupa el historial por antigüedad y fecha local: **hace minutos** (<10 min), **última hora** (hasta 60 min), **hoy** (mismo día calendario), **ayer** (día anterior) y **antes** (más viejo); los grupos vacíos no se muestran. **Transiciones repetidas:** las entradas `estado` consecutivas del mismo pane cuyos rótulos de estado alternan (A→B→A…) dentro de **10 minutos** (`FEED_GROUP_WINDOW_S = 600`), al menos tres eventos, se colapsan en una entrada desplegable `X ↔ Y ×N en 10 min` (por ejemplo `trabajando ↔ quieto ×4 en 10 min`), cerrada por defecto (`aria-expanded="false"`); un clic despliega o pliega los eventos originales anidados debajo, y la agrupación no se persiste. La agrupación corre sobre el historial visible después de los filtros y nunca mezcla panes ni otros tipos. Al llegar al fondo del panel pide `GET /api/tmux/activity?before=<ts más viejo>&limit=100` mientras `more` sea verdadero, acumula las páginas sin duplicados y mezcla el sondeo `since` sin repetir. Los filtros de categoría, proyecto, atención y ventanas silenciadas se aplican también al historial.
  - **Eventos `estado`:** la etiqueta sale de la transición de `light` entre la fila nueva y la anterior del mismo pane: `→ verde` → `empezó a trabajar`; `verde → ámbar` → `terminó`; `→ rojo` → `te necesita`; `ámbar → gris` → `visto`; el resto conserva los rótulos por estado (`pasó a trabajando`, `pide permiso`, `error al final`, `sin cambios hace rato`, `proceso terminado`, `terminó`, `pasó a <estado>`). En un pane privado siempre es `oculto por privacidad`.
  - **Eventos `frase`:** se guardan cuando la frase redactada de un agente cambia de verdad (texto normalizado distinto: se colapsan espacios y los relojes `HH:MM` se normalizan) y como máximo uno cada **150 segundos** por pane; los cambios de atención no están limitados por ese intervalo. El texto se muestra con el estilo más tenue y nunca es texto de pantalla. **Eventos `escribiendo`:** se registran sólo en la transición a typing y se muestran como `✍️ tú escribiendo`.
  - **Eventos `indicacion`:** se generan cuando un agente mapeado recibe una indicación. La fuente principal son los **mensajes nuevos de usuario** en `events.db` (sólo lectura): una única consulta agrupada `user_messages_since` para las sesiones mapeadas, con un cursor por sesión; se ignoran las tool calls (`tool_name`), los textos vacíos, `[empty user message]`, los que empiezan con `<` o con `tool_result`/`[tool_result`, y los mensajes que no tienen texto humano. Como **respaldo** (si no hay mensaje en `events.db`), cuando la caja de entrada se vacía y el pane pasa a `trabajando` en los siguientes **2** barridos (`INDICATION_FALLBACK_SWEEPS`), se registra una indicación sin texto (sólo el prefijo); si cerca del vaciado ya había un mensaje en `events.db` (ventana `INDICATION_MATCH_WINDOW` de **20 s**), no se duplica. **Origen:** `tuya` si en ese pane hubo `typing` en los **30 s** previos (`INDICATION_TYPING_WINDOW`; se usan `last_typing_at` e `input_sent_at`), si no `automática` (por ejemplo un mensaje inyectado con `send-keys` u otro proceso). **Texto:** `📨 recibió indicación (tuya|automática): <primeros 80 caracteres del mensaje, redactados>` (`INDICATION_TEXT_MAX = 80`); en un pane privado y en el respaldo por caja no lleva texto (sólo el prefijo). Con `hide_project_names` se enmascaran nombres de ventana/carpeta; nunca se manda a Qwen; las ventanas silenciadas no generan ni guardan indicaciones. Se guardan en `tmux_feed` con `save_indication_event`, que **colapsa** indicaciones del mismo pane dentro de **10 s** (`INDICATION_COLLAPSE_WINDOW`) en una sola fila; no tienen el límite de 150 s de las frases. Con el filtro de atención activo no se muestran.
  - **Sin movimiento / sin historial:** sin el filtro de atención, si no hay entradas recientes en "Ahora", muestra `sin movimiento en X min · lo último: <label> <tmux_id> hace Y` (usando `last` de la API, ya filtrado, o la entrada más nueva del feed); si no hay historial en absoluto, `todavía no hay historial`; si los filtros ocultan todo el historial, `sin resultados con estos filtros`. **Con el filtro de atención activo y sin nada:** `nada te necesita ahora · lo último que te necesitó: <etiqueta> <tmux_id> hace X` (de `last_attention`), o `nada te necesitó todavía`. Nunca se muestra un “sin datos” vacío.
- **Filtros del panel (se guardan en este navegador, `localStorage` `tmux:live-filters`, y se mandan al servidor):** la página construye la consulta con `hide_cats` (categorías apagadas), `hide_hosts` (máquinas ocultas), `only_host` (sólo esta máquina), `hide_labels` (proyectos ocultos, como `host/label` o una etiqueta sola), `only_label` (sólo este proyecto, mismas formas), `attention=1` (interruptor de atención) y `kinds` (según los chips de indicaciones y frases). El servidor aplica esos filtros a `now`, `feed`, `last` y `last_attention` (también al historial y a "lo último"); al cambiar cualquier filtro se recarga el historial desde cero. Si el servidor es viejo y no acepta los parámetros, la página sigue filtrando en el cliente como antes.
  - **Chips de categoría:** `agente`, `monitor del sistema`, `monitor de flujo`, `servidor`, `shell ejecutando`, `shell inactiva`, `editor`, `ssh`, `otro`. Por defecto están apagados `monitor_flujo` y `monitor_sistema` (van en `hide_cats`); un clic activa o desactiva la categoría.
  - **Filtro por máquina:** un chip por host de `hosts`, con los primeros **4 caracteres** de la máquina (distintivo en mayúsculas, host completo en el `title`) y su nombre. Clic normal oculta esa máquina (`hide_hosts`), o en modo sólo la alterna; Alt+clic o doble clic deja **sólo esa máquina** (`only_host`); **"mostrar todas"** limpia ambos. La casilla **"aplicar también a la vista principal"** (apagada por defecto) aplica ese filtro de máquina también a la vista principal (sólo hosts; categorías y proyectos siguen independientes ahí).
  - **Filtro por proyecto:** chips con las mismas etiquetas de color, **agrupados por máquina**; cada grupo empieza con la abreviatura de 4 caracteres de esa máquina y un chip manda `host/label` (el mismo nombre de proyecto en dos máquinas se puede filtrar por separado; una etiqueta sola en la consulta sigue aplicando a todas las máquinas). Clic normal oculta ese proyecto (`hide_labels`); Alt+clic o doble clic deja **sólo ese** (`only_label`); **"mostrar todos"** limpia el filtro de proyecto.
  - **Chip `indicaciones`:** encendido por defecto y persistido en `localStorage`; cuando está apagado, `kinds` se arma sin `indicacion` (`estado,frase,escribiendo`) y los eventos de indicación se ocultan. Encendido, `kinds` incluye `indicacion`. Se renderizan como `[etiqueta] [punto] tmux_id · 📨 recibió indicación (tuya): …` con clase propia `side-entry-indicacion` y estilo tenue.
  - **Chip `frases`:** encendido por defecto y persistido con los demás filtros del panel (`phrases` dentro de `tmux:live-filters`); cuando está apagado, `frase` se quita de `kinds` (por ejemplo `estado,escribiendo,indicacion`) y los eventos de frase se ocultan del historial, tanto en el servidor como en el filtro del cliente. Los eventos de frase se ven por defecto.
  - **Interruptor "solo lo que te necesita o está para revisar":** manda `attention=1` y deja únicamente eventos del eje atención: panes/eventos con `te_necesita` (rojo) o `para_revisar` (ámbar), más sus resoluciones `visto`/`resuelto`; no muestra indicaciones, frases ni `escribiendo`. Sin nada, muestra `nada te necesita ahora · lo último que te necesitó: <etiqueta> <tmux_id> hace X` (de `last_attention`) o `nada te necesitó todavía`.
  - **Ventanas silenciadas:** las ventanas con `muted = true` no aparecen en el panel en vivo ni entran en `now`, `feed`, `last` ni `last_attention`. Los filtros se guardan sólo en este navegador; el 🔕, en cambio, silencia la ventana para todos y deja de mandar a Qwen.
- **Actualización:** la página pide `GET /api/tmux/activity` cada **5.0 segundos**. La primera vez sin `since`/`before` (hasta `feed_hours` horas) y con los filtros; después con `since` igual al `ts` más nuevo que ya tiene y los mismos filtros; la paginación hacia atrás usa `before=<ts más viejo>`, `limit=100` y los mismos filtros mientras `more` sea verdadero. Las entradas nuevas se agregan sin duplicar (se comparan `ts`, `key`, `kind` y `text`), sin el tope viejo de 60; al cambiar un filtro se descarta el estado acumulado y se pide la carga inicial de nuevo.
- **Clic en una entrada:** busca la tarjeta del pane por su `key`. Si no existe, no hace nada. Si existe, abre los acordeones de su host y su sesión si estaban cerrados, desplaza la página hasta la tarjeta (`scrollIntoView`) y la resalta unos **2 segundos** con un borde/halo que se desvanece (clase `pane-flash`).

### La API `/api/tmux`

`GET /api/tmux` devuelve el documento JSON de la versión 1:

- Raíz: `version`, `generated_at` (segundos epoch), `schema_url`, `counts`, `llm` (`servers`, `queue`, `requests_per_min`) y `hosts`; con filtros trae además `filter` (ver "API para agentes"). Cada entrada de `llm.servers` tiene `name`, `ok`, `inflight`, `last_error` y `cloud` (`true` cuando el servidor no es local, sección 9).
- `counts`: `rojo`, `ambar`, `verde`, `gris` (compatibilidad) y `te_necesita`, `para_revisar`, `trabajando`, `quietos` (Modelo B).
- Cada host: `host`, `local`, `status`, `error`, `scanned_at`, `sessions`; cada sesión: `name`, `custom_order`, `windows` (las ventanas ya vienen en el orden a mostrar: el orden propio guardado si `custom_order` es verdadero, y las nuevas al final por índice de tmux).
- Cada ventana: `index`, `name`, `id`, `label`, `mute_key`, `muted`, `light`, `activity`, `needs`, `review`, `dots`, `summary`, `summary_age_s`, `summary_updated_at`, `summary_revision`, `summary_pane_ids`, `summary_bullets`, `summary_full`, `summary_pending`, `summary_error`, `highlights`, `last_activity` y `panes`.
- Cada pane: `key`, `pane_id`, `index`, `tmux_id`, `top`, `left`, `command`, `category`, `project`, `location`, `detail`, `state`, `activity`, `attention`, `typing`, `light`, `reason`, `reasons`, `provider`, `state_since_s`, `finished_ago_s`, `seen`, `changed_ago_s`, `unchanged_since_s`, `role_label`, `phrase`, `phrase_age_s`, `phrase_error`, `private` y `agent` (o nulo; si hay, `provider`, `session_id`, `name`, `status`, `confidence`, `last_event_ago_s`, `url`).

Detalles de los campos:

- `label` es el nombre visible de la ventana (con `hide_project_names`, `name`, `label` y el texto visible se enmascaran con `masked_label`/`mask_visible_names`); `mute_key` es `host:sesión:nombre de ventana` normalmente y `host:sesión:#<sha1(nombre)[:10]>` con `hide_project_names`; `muted` indica si la clave real está en las ventanas silenciadas (configuración `[tmux] muted` más `tmux_muted`).
- Con `hide_project_names`, `name` y `label` valen `hidden:<16 hex de SHA-256>`, la `mute_key` servida es `host:sesión:#<10 hex de SHA-1 del nombre>`, y `mask_visible_names` reemplaza los nombres reales conocidos de ventana y carpeta por su alias en `phrase`, `detail`, `reason`, `reasons`, `summary`, `summary_bullets`, `summary_full`, `summary_error`, `highlights` (`role_label`, `phrase`), `phrase_error`, `project` y `location`. La `mute_key` servida es estable y los POST la aceptan y resuelven a la clave real (sección "Superficie de escritura").
- `activity` de la ventana es el color del punto de actividad (`verde` si algún pane trabaja, si no `ámbar` si alguno está para revisar, si no `gris`); `light` es su alias. `needs` y `review` cuentan panes con `te_necesita` y `para_revisar`; `dots` son los `light` de los panes en orden de índice.
- El `light` de un pane es el color combinado del tracker de atención (sección 5), no el que proponga el LLM. `activity`, `attention`, `typing`, `reason`, `finished_ago_s` y `seen` completan los dos ejes; `reason` ya viene redactado (es `tú escribiendo` cuando `typing` es verdadero). `reasons` conserva los motivos cortos de las señales.
- `provider` es el proveedor de agente nombrado por el registro de patrones (vacío si ningún patrón de agente coincidió); `state_since_s` son los segundos desde que cambió por última vez la luz del pane (sólo en memoria; nulo cuando no hay datos de atención); `unchanged_since_s` son los segundos desde que el daemon vio por primera vez la pantalla actual sin cambios (`changed_ago_s` es nulo cuando la pantalla no cambió desde que arrancó el daemon). `role_label` es la etiqueta opcional `@rol` (vacía si no está), enmascarada y redactada como el resto del texto visible.
- `summary` y `summary_age_s` salen del resumen guardado de la ventana (sección 9); si no hay resumen, `summary` queda vacío, `summary_age_s`, `summary_updated_at` y `summary_error` quedan nulos, `summary_revision` es `0` y `summary_pane_ids`/`summary_bullets` quedan vacíos. `summary_bullets`, `summary_full` y `highlights` se describen en la sección 9; `summary_pending` dice si la ventana tiene un cambio real de frase, detalle o luz que todavía no está en el resumen, una regeneración en curso o un último intento fallido (o si todavía no hay resumen y la ventana tiene panes). `last_activity` es el pane que cambió más recientemente (sección 6) o nulo: `{key, command, changed_ago_s, phrase}`.
- Ejemplo genérico de resumen de ventana v2 (datos neutros):

```json
{
  "summary": "acme: Claude espera permiso; la shell está libre",
  "summary_bullets": [
    "ORQUESTADOR: Claude espera permiso para ejecutar git push en acme",
    "Shell inactiva en el repo acme"
  ],
  "summary_full": "Claude espera permiso para ejecutar git push en acme; la shell está inactiva en el mismo proyecto.",
  "summary_updated_at": 1800000000.0,
  "summary_revision": 2,
  "summary_pane_ids": ["devbox/%1", "devbox/%2"],
  "summary_pending": false,
  "summary_error": null,
  "highlights": [
    {
      "key": "devbox/%1",
      "pane_id": "%1",
      "tmux_id": "1.0",
      "light": "rojo",
      "role_label": "ORQUESTADOR",
      "phrase": "Claude espera permiso para ejecutar git push en acme",
      "phrase_age_s": 20
    }
  ]
}
```

- `location` la calcula `hub/tmux/location.py` (sección 4), `category` sale de la categoría del pane (sección 4) y `detail` lo devuelve el LLM junto con la frase (sección 8).
- `agent.confidence` es `exacto` (Claude por su registro) o `probable` (otros proveedores por carpeta y actividad; sección 7); `agent.last_event_ago_s` son los segundos desde el último evento conocido de esa sesión, o nulo si no se conoce. `agent.url` se arma con `dashboard_url` y `/?session=<session_id>`.
- Cada pane trae `tmux_id` (`ventana.pane`, el número real de tmux), `top` y `left` (su posición en la ventana, sólo como dato de posición). Las ventanas van por índice y los panes por su índice de tmux (`pane_index`, 0, 1, 2…), no por su posición en pantalla.
- La API no incluye texto de pantalla. `/api/tmux/pane?key=<host>/<pane_id>` devuelve `{"key": ..., "lines": [...]}` con las últimas **40** líneas limpias y redactadas de la captura en memoria (la caja de entrada se sirve vacía, solo `❯`/`┃`, sin texto ni marcador); si el pane es privado devuelve `{"key": ..., "private": true}` sin líneas; si no existe, `{"key": ..., "error": "pane desconocido"}`. El servidor autónomo responde siempre 200 con JSON; el de dashboard sigue sus propias rutas.
- `schema_url` es la ruta relativa del JSON Schema del documento (`/api/tmux/schema`; ver "API para agentes"); todas las agregaciones posteriores (los campos v2 del resumen de ventana y `highlights`) son aditivas y mantienen `version` en 1.

### API para agentes

El documento está pensado para que lo lean agentes además de la página. Los filtros lo acotan sin cambiar su forma:

- `?light=rojo|ambar|verde|gris` deja los panes de ese `light`.
- `?attention=1` (también `true`) deja los panes con luz `rojo` o `ambar` — la misma semántica que `only_attention=true` de la herramienta MCP `get_tmux_overview`; `0`/`false` desactiva el filtro de atención (el eco igual lleva `attention: false`).
- `?host=<nombre>` deja una máquina (un `host` exacto del documento).

Los filtros se combinan con **AND**. Las ventanas, sesiones y hosts que quedan vacíos se podan del árbol (con `attention=0`/`false` no se descarta ningún pane, pero los hosts ya vacíos se podan igual); `counts` conserva los totales **globales** (sin filtrar), y `filter` hace el eco normalizado de lo pedido como `{light?, attention?, host?}`. `filter` aparece sólo cuando se mandó al menos un parámetro; sin parámetros (o con `?` vacío) el documento es igual al de siempre salvo `generated_at` y el nuevo `schema_url`.

`GET /api/tmux/schema` devuelve el JSON Schema (draft 2020-12, `$id` `/api/tmux/schema`) del documento, con una descripción corta para cada campo (raíz, host, sesión, ventana, pane, `agent` y `counts`) y los enums; el documento apunta a él con `"schema_url": "/api/tmux/schema"`. Lo sirven los dos routers (el servidor autónomo de `mool tmux serve` y el daemon con `[tmux] enabled = true`; si no, 404). `version` sigue en 1 porque todos los cambios son aditivos. Los campos nuevos de ventana (`summary_updated_at`, `summary_revision`, `summary_pane_ids`, `summary_bullets`, `summary_full`, `summary_pending`, `summary_error`, `highlights`) se declaran como propiedades opcionales y **no** se agregan al `required` de la ventana: un validador escrito contra el esquema viejo sigue aceptando documentos viejos y nuevos, y el esquema nuevo sigue aceptando documentos de un servidor viejo; el servidor actual los emite siempre.

Enums (los valores se sirven en español y no se renombran):

| Campo | Valores | Nivel |
|---|---|---|
| `state` | `ESPERA`, `ACTIVO`, `QUIETO`, `ERROR`, `MUERTO`, `TRABADO` | pane |
| `attention` | `te_necesita`, `para_revisar`, `nada` | pane |
| `light` | `rojo`, `ambar`, `verde`, `gris` | pane |
| `category` | `agente`, `monitor_sistema`, `monitor_flujo`, `servidor`, `shell_ejecutando`, `shell_inactiva`, `editor`, `ssh`, `otro` | pane |
| `activity` | `trabajando`, `quieto`, `muerto` | pane |
| `activity` / `light` | `verde`, `ambar`, `gris` | ventana (`light` es su alias) |
| `host.status` | `ok`, `sin conexión`, `sin sesiones`, `sin tmux` | host |
| `agent.confidence` | `exacto`, `probable` | pane (`agent`) |

**Vocabulario de ventana vs pane:** la `activity` de un pane es su eje de actividad (`trabajando|quieto|muerto`), mientras que la `activity` de una ventana (y su alias `light`) es un **color resumen** (`verde` si algún pane trabaja, `ambar` si alguno está para revisar, `gris` si no), nunca la palabra de actividad del pane. `dots` son los `light` de los panes en orden de índice. Unificar este vocabulario (por ejemplo que `activity` signifique lo mismo en los dos niveles) sería un `version: 2` opt-in (por ejemplo `?v=2`); **no está implementado** — `version` sigue en 1.

Errores: un valor inválido, un parámetro desconocido, el mismo parámetro repetido con valores distintos o un host inexistente responden **400** con JSON (`Content-Type: application/json`; el servidor autónomo agrega `; charset=utf-8`):

```json
{"error": "invalid value for 'light': 'azul'; accepted: rojo, ambar, verde, gris", "param": "light", "accepted": ["rojo", "ambar", "verde", "gris"]}
```

`param` nombra el parámetro que falla, `error` dice qué está mal y `accepted` lista los valores válidos (para `host`, los hosts del documento; para un parámetro desconocido, los nombres de parámetros aceptados). Los dos routers se comportan igual para `/api/tmux` y `/api/tmux/schema`, y un query string en cualquiera de los dos nunca responde 404.

### La API `/api/tmux/activity`

`GET /api/tmux/activity` devuelve el documento de actividad (versión 1): `version`, `generated_at` (epoch), `now`, `feed`, `more`, `last` y `last_attention`.

Parámetros de consulta:

- **Sin parámetros:** devuelve el feed de las últimas `feed_hours` horas (24 por defecto, acotado por `history_days`) y como máximo `limit` entradas (100 por defecto).
- `since=<epoch>`: sólo eventos con `ts > since` (sondeo incremental de la página).
- `before=<epoch>`: página anterior, sólo eventos con `ts < before` (paginación hacia atrás).
- `limit=<n>`: tamaño de página; por defecto **100**, máximo **500**; un valor inválido o menor o igual a 0 usa 100.
- `attention=1` (también `true`, `yes`, `on`, sin distinguir mayúsculas): deja sólo el eje de atención: en `now`, panes con atención `te_necesita` o `para_revisar`; en `feed`, eventos `estado` con luz roja/ámbar y sus resoluciones (cuando la luz pasa de rojo/ámbar a otro color: `visto` si venía de ámbar, `resuelto` si venía de rojo). Excluye indicaciones, frases y `escribiendo`. Aplica a `now`, `feed` y `last`; `last_attention` queda filtrado por categoría/proyecto/silenciado.
- `hide_cats=a,b`: lista separada por comas de categorías a excluir (las categorías apagadas del panel).
- `hide_hosts=a,b`: lista separada por comas de nombres de máquina a excluir (las máquinas ocultas del panel).
- `only_host=h`: deja sólo esa máquina.
- `hide_labels=x,y`: lista separada por comas de etiquetas de proyecto a excluir; cada token puede ser `host/label` para acotarlo a esa máquina (una etiqueta sola aplica a todas las máquinas).
- `only_label=z`: deja sólo esa etiqueta de proyecto; `host/label` la acota a esa máquina (una etiqueta sola aplica a todas las máquinas).
- `kinds=estado,frase,escribiendo,indicacion`: lista separada por comas de `kind` a incluir; si falta, se incluyen todos. Con el chip de indicaciones apagado, la página manda `estado,frase,escribiendo`; con el chip de frases apagado, también se quita `frase` (`estado,escribiendo,indicacion`). Los filtros se aplican en el servidor a `now`, `feed`, `last` y `last_attention`, y también al historial y a "lo último".
- Si vienen `since` y `before` juntos, gana `since`. `more` es verdadero si hay más eventos elegibles que los de la página; `last` es el evento más nuevo conocido como `{label, tmux_id, ago_s}` (aunque quede fuera de la ventana del feed) o `null`; `last_attention` es el último evento de estado con luz roja/ámbar que pasa los filtros de categoría/proyecto/silenciado, con la misma forma, o `null` si no hubo.

`now` lista los panes en estado `ACTIVO`, los que cambiaron hace menos de **60 segundos** y los que están en `typing`, ordenados por `changed_ago_s` ascendente, hasta **12**. Campos: `key`, `host`, `tmux_id`, `window`, `label`, `category`, `light`, `state`, `changed_ago_s`, `text` y `typing`; si el pane está typing, `text` es `tú escribiendo`. La página sube los panes typing al principio de “Ahora”. Con `attention=1` sólo quedan los panes con `attention` `te_necesita` o `para_revisar`.

`feed` mezcla los eventos de estado de `history` (`kind = "estado"`) con los de `tmux_feed` (`kind = "frase"`, `"escribiendo"` e `"indicacion"`), más nuevos primero. Campos de cada entrada: `ts`, `ago_s`, `key`, `host`, `kind`, `tmux_id`, `window`, `label`, `category`, `light`, `state` y `text`. Los eventos `frase` están limitados a uno cada 150 s por pane, los `escribiendo` se generan en la transición a typing y las `indicacion` se colapsan cada 10 s por pane. Con `attention=1` las entradas de resolución llevan `text` `visto` o `resuelto`. Los textos son los ya redactados (nunca texto de pantalla); en un pane privado, la etiqueta y el texto son `oculto por privacidad`. `hide_project_names` enmascara `name`/`label`/`window` y reemplaza nombres reales de ventana y carpeta en los textos por su alias; `muted` excluye las ventanas silenciadas. La retención de la consulta usa `max(history_days, feed_hours)`; el feed no se limita a 30 minutos ni a 60 entradas.

La ruta existe en el servidor autónomo y en el dashboard cuando `[tmux] enabled = true` (si no, 404, igual que `/api/tmux`). Lee las vistas con `load_views()`, el historial con `load_history()` y los eventos con `load_feed()` del store; para encontrar el estado anterior de cada transición mira las filas previas del historial. Pasa las ventanas silenciadas de `muted_keys()` (configuración más `tmux_muted`), `hide_project_names`, `feed_hours`, `before`, `limit`, y los filtros `attention`, `hide_cats`, `hide_hosts`, `only_host`, `hide_labels`, `only_label` y `kinds`.

### Superficie de escritura

Hay tres `POST` (`seen`, `mute` y `order`) que sólo escriben estado propio de MoolMesh en `tmux.db`; **nunca** escriben en tmux, en `events.db`, en `workspace.db`, en `github.db` ni en datos de proveedores. Existen en el servidor autónomo y, con `[tmux] enabled = true`, en el dashboard; los dos usan `check_write_request` y `handle_write` de `hub/tmux/http.py`.

- **`POST /api/tmux/seen`** — marca como visto:
  - Cuerpo JSON con `{"keys": ["<host>/<pane_id>", ...]}`: marca cada pane indicado cuyo `finished_at` actual exista y no esté ya visto; guarda en `tmux_seen` con `source = "web"`. Respuesta 200: `{"ok": true, "marked": <cantidad>}`.
  - O cuerpo JSON con `{"window": "<host>:<sesión>:<ventana>"}`: marca todos los panes de esa ventana (identificada por la `mute_key` válida). Respuesta 200: `{"ok": true, "marked": <cantidad>}`.
  - Si `keys` no es una lista de strings, `window` no es un texto no vacío o el objeto no trae ninguno de los dos, responde 400 con `{"ok": false, "error": "..."}`. Si `window` es texto pero no tiene forma de `mute_key` válida o no encuentra panes, no marca nada y responde 200 con `marked: 0`; `marked` también puede ser 0 si los panes ya estaban vistos o no tenían finalización.
- **`POST /api/tmux/order`** — orden propio de las tarjetas de una sesión:
  - `{"host": "...", "session": "...", "order": ["host:sesión:ventana", ...]}` guarda el orden; las claves deben ser `mute_key` válidas de ese `host:sesión`, sin duplicados y como máximo 500. Las ventanas del orden anterior que no vengan en la lista se conservan al final, en su orden relativo. `{"host": "...", "session": "...", "reset": true}` borra el orden propio (vuelve al de tmux). Respuesta 200 `{"ok": true}`; forma inválida, 400.
- **`POST /api/tmux/mute`** — silencia o reactiva una ventana:
  - Cuerpo JSON con `{"key": "<host>:<sesión>:<ventana>", "muted": true|false}`. Con `true` hace upsert en `tmux_muted` con `muted_at` actual; con `false` borra la fila. Respuesta 200: `{"ok": true, "muted": <bool>}`.
  - `key` debe ser texto y `muted` booleano; si no, 400. La clave debe tener forma de `mute_key` válida (`host:sesión:ventana`, tres partes no vacías, sin espacios en host ni sesión y sin partes que empiecen con `@` o `%`); si no, 400 con `{"ok": false, "error": "clave inválida"}`.

Reglas comunes de los `POST`:

- **Chequeo de `Host`:** todo pedido al servidor (lectura, SSE o `POST`) revisa primero la cabecera `Host`; un host no permitido recibe `421` JSON `{"ok": false, "error": "Host no permitido"}` (un aviso por host rechazado en el log). Se aceptan: `localhost`, `127.0.0.1`, `::1`, el host del bind cuando es explícito (no `0.0.0.0`, `::` o `*`), el nombre de esta máquina y `[dashboard] allowed_hosts` (compartida con el dashboard; ver el README).
- **Mismo origen:** si viene cabecera `Origin`, su esquema debe ser `http` o `https` y su `host:puerto` debe coincidir con la cabecera `Host` (sin distinguir mayúsculas); si no, 403 `{"ok": false, "error": "origen no permitido"}`. Si no hay `Origin` (por ejemplo `curl` o una herramienta local), se acepta.
- **JSON obligatorio:** `Content-Type` debe ser `application/json` (se permiten parámetros como `; charset=utf-8`); si no, 415. El cuerpo tiene un máximo de **16 KiB**; si se pasa, 400. JSON inválido, cuerpo que no es un objeto o campos inválidos dan 400. Cualquier otra ruta da 404.
- **Claves servidas:** con `hide_project_names`, las ventanas se sirven con `mute_key` hasheada (`host:sesión:#<sha1(name)[:10]>`); `seen` (window), `mute` y `order` aceptan esas claves servidas y las resuelven a la clave real con `resolve_window_key` antes de guardar o buscar (también aceptan claves reales si coinciden con una ventana conocida).
- **Respuestas:** todas son JSON (`Content-Type: application/json; charset=utf-8`) con `ok` booleano y, en error, `error`; ninguna respuesta lleva `Access-Control-Allow-Origin` (no hay CORS). El estado de visto y silenciado también se escribe automáticamente en `tmux_seen` con `source = "tmux"` cuando corresponde (sección 5).

### `mool tmux status [--json]`

- Si `~/.moolmesh/tmux.db` no existe, o existe pero no tiene ni hosts ni vistas guardadas, hace un barrido local único: `collect_local` con el nombre de esta máquina, mapea sesiones de Claude, aplica la lista de privacidad de la vista (sección 7) y pasa los panes por `AttentionTracker` con `Params.for_sweep(config.tmux_local_interval)`. No escribe en la base, no consulta hosts remotos y no llama al LLM; las frases quedan vacías.
- Si la base ya tiene datos, lee las vistas, los resúmenes y las ventanas silenciadas guardadas (`store.load_muted()`) y las suma a `[tmux] muted`.
- Sin `--json`: imprime una línea por host con estado distinto de `ok`; por cada ventana una línea `ventana <host> <sesión>:<índice> · <label>  actividad: <activity>  🔴 <needs> 🟡 <review>`; por cada pane una línea con el punto de color (`🔴`, `🟡`, `🟢`, `⚪`), `light`, estado, `activity`, `attention`, `host sesión:ventana.pane`, comando, `[proyecto]`, el texto de la frase (o los motivos separados por coma) y la antigüedad de la última captura en `s`/`m`/`h`/`d`; al final, los contadores del Modelo B: `te_necesita: N  para_revisar: N  trabajando: N  quietos: N`.
- Con `--json`: imprime el mismo documento que `/api/tmux` con `api_document`, en JSON indentado y UTF-8, pasando las ventanas silenciadas y `hide_project_names`; en `llm` va `{}` (no se consulta el estado del cliente LLM).

### `mool tmux privacy-check [--json]`

Diagnostica la privacidad de `[tmux]`: lee la lista de privacidad activa de `/tmux` (`privacy`: `shared`, `own` u `off`, sección 7) y los panes actuales, de la foto guardada en `~/.moolmesh/tmux.db` cuando tiene panes, o si no de un `collect_local` local único (no escribe la base, no consulta hosts remotos y no llama al LLM). Imprime el modo de privacidad, el modo de coincidencia (`privacy_match`), el total de panes y los privados, y **por término** a cuántos panes oculta ese término (las superposiciones cuentan en cada término; `private` cuenta la unión). **Nunca** imprime rutas, ids ni nombres de panes, nombres de ventana o sesión, títulos ni comandos; los términos se muestran porque vienen de la configuración del usuario. Con `--json` imprime `{"privacy", "match", "panes", "private", "terms": [{"term", "panes"}]}`.

### `mool tmux serve [--host H] [--port P]`

Levanta un servidor HTTP sólo de tmux (sin los demás watchers del daemon), por defecto en `localhost` y puerto `5201`. Arranca el servicio de tmux y expone:

- `GET /` → redirección 302 a `/tmux`.
- `GET /tmux` → la página estática `tmux.html`.
- `GET /api/tmux` → el documento JSON; acepta `?light=...`, `?attention=1` y `?host=...` (AND; ver "API para agentes"), con un JSON 400 si los parámetros son inválidos.
- `GET /api/tmux/schema` → el JSON Schema (draft 2020-12) del documento.
- `GET /api/tmux/activity?since=...&before=...&limit=...&attention=1&hide_cats=...&hide_hosts=...&only_host=...&hide_labels=...&only_label=...&kinds=...` → el documento de actividad (`since`, `before`, `limit` y los filtros son opcionales; valores inválidos se ignoran o usan el default).
- `GET /api/tmux/pane?key=...` → la cola redactada (o el aviso de privacidad / pane desconocido).
- `GET /health` → `{"status": "healthy", "mode": "tmux-only", "version": <versión instalada>}`.
- `POST /api/tmux/seen`, `POST /api/tmux/mute` y `POST /api/tmux/order` → la superficie de escritura (arriba).
- Cualquier otra ruta → 404. Todo pedido revisa primero la cabecera `Host` (421 JSON si el host no está permitido; nombres aceptados: `localhost`, `127.0.0.1`, `::1`, el host del bind cuando es explícito, el nombre de esta máquina y `[dashboard] allowed_hosts`). Los JSON de lectura llevan `Content-Type: application/json; charset=utf-8` y ninguna respuesta lleva `Access-Control-Allow-Origin` (no hay CORS); el HTML, `text/html; charset=utf-8`.

Atiende `SIGINT` y `SIGTERM`: cierra el servidor y detiene los hilos del servicio.

### `mool tmux demo [--stop]`

Crea una sesión local desechable de tmux llamada **`mool-demo`** con scripts falsos de bash (sin agentes reales, sin red y sin LLM), escritos en su propio directorio temporal bajo `$XDG_RUNTIME_DIR` o `tempfile`. Es un banco de pruebas local para `/tmux`, capturas y onboarding; no reproduce la estación de nadie:

- Ventana **`agentes`** (3 panes): uno "trabajando" (spinner `⠋⠙⠹…` y una línea con `esc to interrupt` que cambia cada segundo), uno "pidiendo permiso" (`Do you want to proceed? (y/n)` y `❯ 1. Yes`) y uno que "terminó" (trabaja unos **20 s** y queda quieto con un prompt `❯`).
- Ventana **`build`** (2 panes): un comando que falla y deja `Error:` / `FAILED` al final de una shell, y una shell inactiva.
- Ventana **`sistema`** (2 panes): `top` (o `htop` si existe) y un servidor de log falso que imprime una línea cada 2 s (el nombre de su script contiene `serve`).

Si la sesión ya existe, avisa y no la pisa. `--stop` mata sólo `mool-demo` con `tmux kill-session -t mool-demo`. Sin `tmux` instalado, imprime un mensaje claro y sale con código **1**. La salida dice cómo verla (`mool tmux serve` y abrir `/tmux`, o `tmux attach -t mool-demo`) y cómo borrarla (`mool tmux demo --stop`).

Colores esperados en la demo (regla A por defecto, sin roles y sin LLM):

| Pane | Qué muestra | Color esperado |
|---|---|---|
| `agentes.0` | Spinner trabajando y `esc to interrupt` | **Verde** (`trabajando`). |
| `agentes.1` | `Do you want to proceed?` y `❯ 1. Yes` | **Rojo** (`te necesita: pide permiso`). |
| `agentes.2` | Trabaja ~20 s y queda quieto con `❯` | **Verde** mientras trabaja (y durante `green_exit`, 120 s); después **ámbar** (`para_revisar`, regla A con origen desconocido, `shell_ejecutando`), hasta marcarlo visto o que pase `review_expires`. |
| `build.0` | Comando fallido con `Error:` / `FAILED` y prompt de shell | **Rojo** (`te necesita: error al final`) durante `error_red` (10 min); después **ámbar** (`para_revisar`, origen error) hasta verlo o que venza. |
| `build.1` | Shell inactiva | **Gris** (shell quieta). |
| `sistema.0` | `top` / `htop` | **Verde** mientras siga actualizando la pantalla. |
| `sistema.1` | Línea de log falsa de `serve` cada 2 s | **Verde** mientras el log siga cambiando la pantalla. |

Abrir el popover de un pane ámbar cuenta como visto (sección 5), así que `agentes.2` y `build.0` pasan a gris una vez revisados.

### La herramienta MCP

`get_tmux_overview(only_attention: bool = False)` lee la última foto guardada en `~/.moolmesh/tmux.db` en modo sólo lectura. No ejecuta tmux, no llama al LLM y nunca incluye texto de pantalla. Devuelve el documento `/api/tmux` (con `llm` vacío: servidores `[]`, cola 0 y pedidos por minuto 0). Detalles:

- Si la base no existe, devuelve `version` 1, `hosts` vacío, contadores en cero y la nota: `tmux observer has no data yet: enable [tmux] in config.toml or run mool tmux serve`.
- Si la base está ilegible, devuelve `version` 1, `hosts` vacío, contadores en cero y `error: "tmux observer database is unreadable"`.
- Respeta `hide_project_names` (nombres, etiquetas y claves servidas enmascarados) y el orden propio guardado. Con `only_attention=true` deja sólo panes de color `rojo` o `ámbar`, elimina ventanas y sesiones que quedan vacías (los hosts se conservan) y recalcula los contadores de color (`rojo`, `ambar`, `verde`, `gris`) con los panes que quedan.
- Sea cual sea `[tmux] privacy` (`shared`, `own` u `off`), vuelve a aplicar siempre la `denylist_file` compartida a la foto guardada (con el modo `privacy_match` configurado): los panes cuya ruta coincide salen privados (sin frase, proyecto y ubicación vacíos) y sus ventanas pierden el resumen guardado. El resto de MoolMesh conserva su propio manejo de privacidad.
- Si el proceso MCP está desactualizado respecto de la versión instalada, la respuesta agrega la clave `stale_server`.

Fuente: `hub/dashboard/static/tmux.html` (`labelColor`, `LABEL_PALETTE`, `renderWindow`, `renderDialog`, `openPane`, `renderLiveFilters`, `updateTitleAndFavicon`, `renderSideEntry`, `activityFilterQuery`, `activityQueryString`, `reloadActivity`, `activityBucket`, `renderFeedList`, `renderNowList`, `lastAttentionInfo`, `attentionEmptyMessage`, `loadMoreActivity`, `pollActivity`, `typingChip`, `roleLabelChip`), `hub/dashboard/server.py` (`DashboardServer._make_handler`, rutas `/tmux`, `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane`, `POST /api/tmux/seen`, `POST /api/tmux/mute`, `POST /api/tmux/order`), `hub/tmux/http.py` (`serve`, `_handler_for`, `api_tmux_payload`, `check_write_request`, `handle_write`, `read_request_body`, `activity_payload`, `parse_since`, `parse_before`, `parse_limit`, `attention`, `hide_cats`, `hide_labels`, `only_label`, `kinds`, `WRITE_PATHS`, `MAX_WRITE_BODY`), `hub/tmux/activity.py` (`activity_document`, `_window_name`, `_feed_text`, `_entry_label`, `_normalize_feed_row`, `_mask_entry_text`, `is_attention_entry`, `last_of`, `NOW_ACTIVE_S`, `NOW_MAX`, `DEFAULT_FEED_HOURS`, `DEFAULT_LIMIT`, `MAX_LIMIT`, `LABEL_WORDS`, `TYPING_TEXT`), `hub/tmux/screen.py` (`typed_text`, `normalize`), `hub/tmux/collector.py` (`_input_hash`, `descendant_proc_args`), `hub/tmux/agents.py` (`user_messages_since`, `last_agent_turns`), `hub/tmux/question.py` (`classify`, `registry_rules`, `STRONG`, `WEAK`), `hub/tmux/patterns.py` (`load_patterns`, `Patterns.find_agent`, `clear_cache`), `hub/tmux/attention.py` (`AttentionTracker.update`, `AttentionTracker._wants_review`, `AttentionTracker.restore_reviews`, `AttentionTracker.pending_reviews`, `last_typing_at`, `input_sent_at`, `ORIGIN_YOURS`, `ORIGIN_AUTOMATIC`, `ROLE_AUTO`, `ROLE_SUPERVISED`, `ROLE_SILENT`), `hub/tmux/service.py` (`TmuxService.document`, `TmuxService.pane_tail`, `TmuxService.mark_seen`, `TmuxService.mark_window_seen`, `TmuxService.set_muted`, `TmuxService.muted_keys`, `TmuxService.resolve_window_key`, `TmuxService._refresh_questions`, `TmuxService._update_attention_locked`, `TmuxService._record_phrase_event`, `TmuxService._collect_typing_events_locked`, `TmuxService._collect_indication_events_locked`, `TmuxService._warn_cloud_servers`, `PHRASE_FEED_MIN_INTERVAL`, `TYPING_FEED_TEXT`, `INDICATION_COLLAPSE_WINDOW`, `INDICATION_TYPING_WINDOW`, `INDICATION_FALLBACK_SWEEPS`, `INDICATION_MATCH_WINDOW`, `INDICATION_TEXT_MAX`, `EVENT_TIMES_TTL`), `hub/tmux/filters.py` (`parse_tmux_filter`, `filter_document`), `hub/tmux/model.py` (`api_document`, `served_window_key`, `mask_visible_names`, `PaneRaw.role`, `PaneRaw.role_label`), `hub/tmux/schema.py` (`api_schema`), `hub/tmux/store.py` (`tmux_feed`, `tmux_review`, `save_reviews`, `load_reviews`, `add_feed_event`, `save_indication_event`, `load_feed`), `hub/tmux/demo.py` (`DEMO_SESSION`, `create_demo`, `stop_demo`, `demo_instructions`), `hub/tmux/llm.py` (`LLMServer`, `resolve_key`, `server_is_local`), `hub/cli.py` (`cmd_tmux_status`, `cmd_tmux_privacy_check`, `_tmux_privacy_paths`, `cmd_tmux_serve`, `cmd_tmux_demo`), `hub/mcp_server.py` (`_get_tmux_overview`, `get_tmux_overview`), `hub/config.py` (`tmux_feed_hours`, `tmux_review_expires_minutes`, `tmux_privacy_match`, `TMUX_PRIVACY_MATCHES`, `_tmux_llm_servers`).

## 12. Configuraciones de ejemplo

Estas son **plantillas de configuración de ejemplo para copiar y editar**, no modos del programa. El comportamiento por defecto es la regla A (sección 5), sin roles, sin ventanas silenciadas y sin LLM; cada persona toma sólo lo que le sirve a su forma de trabajar.

### supervisor

- **Comportamiento:** regla A por defecto. Un turno terminado queda en ámbar para revisar cuando la última indicación fue tuya (o de origen desconocido); las indicaciones automáticas terminan en gris. No hay que configurar nada.
- **LLM opcional:** agregar un servidor local (Ollama, LM Studio o vLLM, sección 9) para que la vista muestre además frases; sin él muestra sólo señales programáticas.
- Ejemplo:

```toml
[tmux]
enabled = true
# review_expires_minutes = 60

[[tmux.llm_servers]]
name = "ollama"
url = "http://localhost:11434/v1"
model = "qwen2.5:14b"
```

### solo-alertas

- **Comportamiento:** se quiere sólo la atención roja. Marcar a los agentes (o su ventana/sesión) con `@mool-role silencioso` para que los turnos terminados nunca entren en revisión; permiso, pregunta, error, trabado y muerto siguen poniendo rojo. Mantener un `review_expires_minutes` corto para cualquier pane que siga con la regla A.
- Ejemplo:

```bash
tmux set-option -p @mool-role silencioso
tmux set-option -w @mool-role silencioso
```

```toml
[tmux]
enabled = true
review_expires_minutes = 15
```

### silencioso

- **Comportamiento:** silenciar las ventanas que no importan (🔕 en la página o `[tmux] muted`) y opcionalmente fijar `@mool-role silencioso` en esos agentes para que los turnos terminados nunca entren en revisión. Las ventanas silenciadas quedan colapsadas y atenuadas en la página, ocultas en el panel en vivo y nunca se mandan al LLM; la tarjeta sigue mostrando su distintivo `🔴 n` cuando un pane te necesita (silenciar nunca esconde un permiso pendiente).
- Ejemplo:

```toml
[tmux]
enabled = true
muted = ["devbox:work:build", "devbox:work:logs"]
```

```bash
tmux set-option -s @mool-role silencioso
```
