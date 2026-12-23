# El observador de tmux, explicado

English: [TMUX.md](TMUX.md)

Este documento cuenta qué hace el observador de tmux de MoolMesh, con las reglas y números tal como están en el código. Está pensado para leerlo sin ser programador de este código.

## 1. En una frase

MoolMesh mira los panes de tmux de esta máquina y de hosts remotos por SSH, calcula para cada pane un estado y un color (el semáforo) y, si hay un servidor de LLM configurado, le pide una frase corta en español; guarda la foto actual y un historial en `~/.moolmesh/tmux.db`.

Lo que **no** hace: nunca escribe en tmux. Sólo usa dos comandos de lectura, `list-panes` y `capture-pane`; no manda teclas, no crea ni mata sesiones, ventanas o panes. El texto crudo de las pantallas tampoco se guarda en disco.

Fuente: `hub/tmux/__init__.py` (docstring del paquete), `hub/tmux/collector.py` (docstring del módulo, `collect_local`, `collect_remote`), `hub/tmux/store.py` (docstring del módulo).

## 2. Qué se lee de tmux y cada cuánto

### La lista de panes: `list-panes`

Se ejecuta:

```
tmux list-panes -a -F '<formato>'
```

`-a` pide todos los panes de todas las sesiones. El formato tiene **17 campos** separados por tabulaciones. En este orden:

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
17. `pane_title` — título del pane.

La línea se parte con un máximo de **16 separadores**, así el título (que puede tener tabulaciones) se queda entero como último campo. También se aceptan filas con el formato viejo de 15 campos (sin `pane_top` ni `pane_left`): en ese caso las dos posiciones quedan en 0. Una línea que no tenga 17 ni 15 campos, o que no se pueda convertir a número, se salta con un aviso en el log; las demás siguen.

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

- en la línea de entrada de Claude (la que empieza con `❯`, aunque tenga espacios o un borde `│` delante) se corta todo lo que viene después del código de texto atenuado (`ESC[2m`): esa es la sugerencia gris, y **nunca** se lee ni se manda. Se quitan los espacios no separables que Claude pone después del `❯`.
- si en esa línea quedó texto que la persona escribió y no envió, la línea pasa a ser `❯ [texto escrito sin enviar] <texto>`; si no quedó nada, queda solo `❯`.
- después se borran todos los códigos de color y de control del resto de la pantalla.

Desde acá en adelante, "la captura" es este texto ya normalizado (sin colores y sin la sugerencia gris).

Fuente: `hub/tmux/screen.py` (`normalize`).

Si `capture-pane` falla en un pane, se registra un aviso y ese pane queda con contenido vacío; el resto del barrido sigue.

### Los procesos hijos de cada pane

`pane_current_command` no alcanza para saber qué corre de verdad dentro de un pane: muchas veces es el intérprete (`bash`, `python`, `node`) que lanzó otro programa o un script. Para reconocer la categoría y al agente, el colector mira también los procesos descendientes del pane:

- **Dónde se leen:** en local, después de `list-panes`, se corre `ps -eo pid=,ppid=,comm=,args=` (tiempo máximo **10 segundos**). En remoto, el mismo `ps` va dentro del único comando `ssh`, después de las capturas y de la marca `@@MOOL-PROCS@@`. Cada línea de `ps` se lee como `pid`, `ppid` (pid del padre), `comm` y `args`.
- **Qué se toma de cada proceso:** partiendo del `pane_pid`, se recorre el árbol de hijos por `ppid` (primero los hijos directos, después los suyos, en orden) y se guarda sólo el **nombre base** (`comm` sin ruta), sin argumentos. Los nombres repetidos no se repiten. Se corta a los **20 nombres**.
- **Intérpretes:** si un proceso es `bash`, `sh`, `zsh`, `python`, `python3` o `node`, además se guarda el nombre base del script que ejecuta: se separa `args` en palabras (como las separaría la terminal), se saltean las opciones que empiezan con `-`, y las opciones `-c`, `-m`, `-e` o `--eval` cortan la búsqueda (no hay script que anotar). Nunca se guardan los argumentos completos, sólo el nombre base del script.
- Si `ps` falla o no devuelve nada, se registra un aviso y los panes quedan sin lista de procesos; la captura sigue igual.
- **Qué no se hace con esto:** los nombres de procesos viven sólo en memoria durante el barrido; no se guardan en `tmux.db` y no salen en la API. Se usan para la categoría y para el mapeo de agentes.

Fuente: `hub/tmux/collector.py` (`descendant_procs`, `parse_ps`, `_script_basename`, `_local_ps`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`).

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

Fuente: `hub/tmux/collector.py` (`LIST_FORMAT`, `parse_list_panes`, `parse_ps`, `descendant_procs`, `_script_basename`, `_local_ps`, `capture_args`, `collect_local`, `remote_script`, `parse_remote_output`, `collect_remote`), `hub/tmux/service.py` (`TmuxService.start`, `TmuxService._loop`, `TmuxService.sweep_local`, `TmuxService.sweep_remote`), `hub/tmux/model.py` (`HostStatus`).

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
- `light`: el color que propuso el LLM (puede ser nulo).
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
- `text`: el resumen.
- `generated_at`: cuándo se generó (epoch).
- `server`: servidor LLM que respondió.
- `error`: error del último intento.

**`history`** — historial compacto de cambios:

- `id`: número autoincremental.
- `ts`: momento del cambio (epoch).
- `key`: el pane.
- `state`: estado en ese momento.
- `light`: color en ese momento.

Se agrega una fila a `history` cuando un pane aparece por primera vez o cuando su `state` o su `light` cambian respecto del guardado anterior de ese host. No se guarda una fila por cada barrido si nada cambió.

### Retención y permisos

- Sólo se poda el historial: `prune(days, now)` borra de `history` las filas con `ts` anterior a `now - days * 86400` (86400 segundos por día). `history_days` es **7** por defecto. No se borran las otras tablas con esta poda.
- La poda se intenta como mucho una vez por hora (cuando pasaron **3600 segundos** desde la última), desde el hilo que refresca las frases.
- El archivo de la base se deja con permisos `0600`: sólo su dueño puede leerlo o escribirlo. Si no se puede cambiar el permiso, se registra un aviso.
- Al guardar un barrido, se actualizan `hosts` y `panes`, y se borran de `panes` los panes de ese host que ya no aparecen. Las frases y resúmenes se guardan cuando se generan.

### Lo que nunca se guarda

- **El texto de la pantalla** capturado por `capture-pane` no tiene columna en ninguna tabla y no se guarda en disco. Al cargar las vistas desde la base, el contenido de cada pane queda vacío. La cola que muestra `/api/tmux/pane` se arma en memoria con la última captura y se redacta; si el proceso se reinicia, se pierde hasta el próximo barrido.
- **Los nombres de procesos hijos** (`descendant_procs`) viven sólo en memoria durante el barrido; no tienen columna en la base y no salen en la API.
- La clave de la API del LLM no se guarda en `tmux.db` ni en `config.toml`: se lee al vuelo desde `key_file` y `key_var` (ver sección 7).
- Sí se guardan metadatos como la ruta (`path`), el título (`title`), el comando (`command`), el nombre de proyecto (`project`) y la categoría (`category`); no son "texto de pantalla".

Fuente: `hub/tmux/store.py` (`_SCHEMA`, `TmuxStore.__init__`, `save_sweep`, `save_phrase`, `clear_llm_category`, `save_summary`, `load_views`, `prune`), `hub/tmux/model.py` (`PaneRaw`, `Phrase`, `AgentLink`), `hub/tmux/service.py` (`TmuxService._phrases_loop`, `TmuxService.refresh_phrases`, `TmuxService._apply_categories`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/collector.py` (`descendant_procs`).

## 4. Los estados de un pane

Los estados posibles son **ESPERA, ACTIVO, QUIETO, ERROR, MUERTO y TRABADO**. Se evalúan en orden y gana la primera regla que coincide:

1. **MUERTO** — tmux dice que el pane está muerto (`pane_dead` = 1). Motivo: `proceso terminado`.
2. **ESPERA** — pide permiso o pregunta. Se miran las últimas **15 líneas no vacías** de la captura y alguna debe coincidir con este patrón (una expresión regular: una plantilla de texto):
   `Permission required|Allow once|Allow always|Do you want to|\(y/n\)|\[y/N\]|\[Y/n\]`.
   Motivo: `pide permiso`.
3. **ERROR** — sólo si el comando actual del pane (sin espacios al costado) es un shell de esta lista: `bash`, `zsh`, `sh`, `fish`, `dash`. Se miran las últimas **6 líneas no vacías** y alguna debe coincidir con:
   `Traceback \(most recent call last\)|^\s*\w*Error:|^error[:\[]|FAILED|command not found|Segmentation fault`.
   Motivo: `error al final`. Si el comando no es un shell, esta regla no se evalúa.
4. **ACTIVO / TRABADO** — se miran las últimas **15 líneas no vacías** y alguna debe coincidir, sin distinguir mayúsculas, con `esc (to )?interrupt` (por ejemplo "esc to interrupt"). Si coincide:
   - si `now - changed_at < 600` segundos (**10 minutos**), el estado es **ACTIVO**;
   - si `now - changed_at >= 600` segundos (**10 minutos**), el estado es **TRABADO** y el motivo es `sin cambios hace N min`, donde N son los minutos enteros (`(now - changed_at) // 60`).
5. **QUIETO** — es el estado por defecto (inactivo). Tiene varios casos:
   - Si el comando es de agente — `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi` — y `now - changed_at < 7200` segundos (**120 minutos**, 2 horas): estado QUIETO, color ámbar, motivo `terminó, espera instrucción`. Si pasaron 7200 segundos o más, no entra otra regla: queda QUIETO y gris, sin motivo.
   - Si el comando **no** es un shell (y no es de agente, porque esa rama ya se tomó): si `now - changed_at >= 600` segundos (**10 minutos**) queda QUIETO, color ámbar, motivo `sin salida hace N min`; si pasó menos, QUIETO, color verde, motivo `trabajando`.
   - Si el comando es un shell y no apareció ninguna señal anterior: QUIETO, color gris, sin motivo.

`now` es la hora actual y `changed_at` es el momento del último cambio detectado de la pantalla (se explica en la sección 6). Si la ruta del pane es privada, además se agrega el motivo `oculto por privacidad` y el proyecto queda vacío, sin cambiar el estado ni el color.

Fuente: `hub/tmux/signals.py` (`SignalTracker._evaluate`, `bottom`, `AGENT_COMMANDS`, `SHELLS`, `_WAITING_RE`, `_ACTIVE_RE`, `_ERROR_RE`, `_minutes`), `hub/tmux/model.py` (`STATES`).

### Dónde está parado cada pane (ubicación)

Cada pane lleva una etiqueta legible de su carpeta actual (`location`), nunca la ruta completa:

- `/` → `raíz del sistema`; la carpeta personal → `home`; `/tmp` o algo debajo → `/tmp`.
- En la máquina local se sube desde la carpeta buscando una que tenga `.git` (sin pasar de la carpeta personal ni de `/`); si la hay → `proyecto <nombre>`.
- Si no hay proyecto: dentro de la carpeta personal, a 1 o 2 niveles → `~/<ruta>`; más hondo, o fuera de la carpeta personal → `carpeta <nombre>`.
- En hosts remotos no se toca el disco: solo las reglas de `/`, carpeta personal (`/home/<usuario>` o `/Users/<usuario>`), `/tmp` y `carpeta <nombre>`.
- Los nombres pasan por `hide_project_names`; un pane privado (denylist) queda sin ubicación.

Fuente: `hub/tmux/location.py` (`describe`), `hub/tmux/signals.py` (`SignalTracker._evaluate`).

### Categorías de pane

Cada pane recibe una categoría programática (sin LLM) con `categorize(command, procs, title)`, mirando el comando, los nombres de procesos hijos y el título. Todo se compara en minúsculas y sin tildes; de cada nombre se toma sólo el último tramo después de `/`. Se evalúan en este orden y gana la primera regla:

| Categoría | Cómo se detecta (en orden) | Cómo se ve en la página |
|---|---|---|
| `agente` | Algún nombre está en `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi`, `antigravity`. | Tarjeta completa: `tmux_id`, proveedor, frase destacada, `detail` de hasta 3 líneas con “ver más” que abre el popover, ubicación y enlace a la sesión. Si la confianza es `probable` muestra el chip `probable` (tooltip: “mapeo por carpeta y actividad”); si hay último evento, “último evento hace X”. |
| `monitor_sistema` | Algún nombre está en `htop`, `btop`, `top`, `nvtop`, `glances`, `atop`, `sensors`, `nvidia-smi`. | Una sola línea monoespaciada: `tmux_id`, punto de color y frase; sin detalle visible. |
| `monitor_flujo` | Algún nombre contiene `monitor`, `vigia`, `status`, `estado`, `dashboard` o `watch`, o el título contiene alguna de esas palabras. | Una sola línea corta: `tmux_id`, punto y frase, con letra más chica. |
| `servidor` | Algún nombre está en `tail`, `journalctl`, `less`, `lnav`, o contiene `log`, `serve`, `server` o `daemon`, o está en `uvicorn`, `gunicorn`, `node`; o algo contiene `http.server` (nombre, comando o título); o hay `npm`, `pnpm` o `yarn` con `dev` o `start` entre los nombres o palabras del comando. | Una línea: `tmux_id`, punto, comando y frase. |
| `editor` | Algún nombre está en `vim`, `nvim`, `nano`, `emacs`, `hx`. | Compacta: una línea. |
| `ssh` | Algún nombre está en `ssh`, `mosh`. | Compacta: una línea. |
| `shell_inactiva` | El comando base es un shell (`bash`, `zsh`, `sh`, `fish`, `dash`) y todos los procesos hijos conocidos también son shells (o no hay procesos). | Mínima: una fila chica o chip `tmux_id · shell · <ubicación>`, en gris tenue. |
| `shell_ejecutando` | El comando base no está vacío y no cayó en ninguna categoría anterior (por ejemplo, un shell con un proceso hijo que no es shell o cualquier otro comando). | Media: `tmux_id`, comando y frase en una o dos líneas. |
| `otro` | No hubo comando base. | Compacta: una línea. |

Todas las tarjetas se apilan en una columna dentro de la tarjeta de pestaña, en orden de índice de pane, y todas abren el popover al hacer clic; un rótulo chico de categoría ayuda a leerlas de un vistazo.

**Corrección del LLM (`categoria`):** el JSON puede traer la categoría corregida. Si es un texto y, en minúsculas y sin espacios, coincide con una de las nueve categorías, `phrase_for_pane` la guarda en `llm_category`; si no, queda vacío. El servicio la aplica sólo si difiere de la programática y firma con `llm_category_cmd`: comando sin espacios y, si hay procesos, `|` seguido de los nombres de procesos ordenados y sin repetir. Esa corrección se reutiliza mientras la firma no cambie; si cambia el comando o los procesos, se descarta y se borra de `phrases` (`clear_llm_category`). Si la categoría corregida coincide con la programática o no es válida, no se guarda como corrección.

Fuente: `hub/tmux/category.py` (`categorize`, `_fold`, `_base`, `_is_server`, `_AGENTS`, `_SYSTEM_MONITORS`, `_FLOW_WORDS`, `_LOG_COMMANDS`, `_SERVER_WORDS`, `_SERVER_COMMANDS`, `_PACKAGE_RUNNERS`, `_EDITORS`, `_SSH`, `_SHELLS`), `hub/tmux/service.py` (`_category_signature`, `_programmatic_category`, `_apply_categories`, `_resolve_category`, `_clear_stored_category`), `hub/tmux/llm.py` (`_llm_category`, `_validated_phrase`, `phrase_for_pane`), `hub/tmux/store.py` (`clear_llm_category`, `_SCHEMA`), `hub/dashboard/static/tmux.html` (`renderPane` y estilos `pane-cat-*`).

## 5. El semáforo, regla por regla

Las reglas se evalúan en el orden de la tabla: la primera fila que coincide gana. Los umbrales se muestran en minutos (y en segundos entre paréntesis).

| Prioridad | Condición | Estado | Color | Motivo |
|---|---|---|---|---|
| 1 | `pane_dead` = 1 | MUERTO | rojo | `proceso terminado` |
| 2 | Alguna de las últimas 15 líneas no vacías coincide con el patrón de espera | ESPERA | rojo | `pide permiso` |
| 3 | El comando es un shell y alguna de las últimas 6 líneas no vacías coincide con el patrón de error | ERROR | rojo | `error al final` |
| 4 | Alguna de las últimas 15 líneas no vacías coincide con el patrón de actividad y `now - changed_at < 10 min` (600 s) | ACTIVO | verde | `trabajando` |
| 5 | Igual a la fila 4, pero `now - changed_at >= 10 min` (600 s) | TRABADO | rojo | `sin cambios hace N min` |
| 6 | El comando es de agente y `now - changed_at < 120 min` (7200 s) | QUIETO | ámbar (`ambar`) | `terminó, espera instrucción` |
| 7 | El comando no es shell (ni agente) y `now - changed_at >= 10 min` (600 s) | QUIETO | ámbar (`ambar`) | `sin salida hace N min` |
| 8 | El comando no es shell (ni agente) y `now - changed_at < 10 min` (600 s) | QUIETO | verde | `trabajando` |
| 9 | Ninguna de las anteriores (incluye shell sin señal y comando de agente con 120 min o más) | QUIETO | gris | (sin motivo) |

Los patrones de las filas 2, 3 y 4 son los de la sección 4. Las filas 4 y 5 son el mismo detector según el umbral; las filas 7 y 8 también. En un pane privado se agrega el motivo `oculto por privacidad`, pero no cambia la fila elegida.

### Cómo se combina con el color que propone el LLM

El LLM devuelve un color en `semaforo`. La función `merge_light(programmatic, llm)` hace:

- Si el color programático es `rojo`, devuelve `rojo` siempre: el rojo programático no se apaga nunca.
- Si el LLM propuso uno de los cuatro colores válidos (`rojo`, `ambar`, `verde`, `gris`), devuelve el del LLM (puede subir o bajar el nivel, salvo el rojo programático).
- Si el LLM no propuso un color válido (o no hay frase), devuelve el programático; si tampoco es válido, `gris`.

La propiedad `PaneView.light` agrega una condición: el color del LLM **sólo vale para la pantalla exacta que describió**. Un hash es una huella digital del contenido; se calcula con SHA-1 (un resumen del texto de la pantalla). La frase guarda en `content_hash` el hash de la pantalla con la que se armó. `PaneView.light` usa el color del LLM sólo si la frase existe, su `content_hash` no está vacío y coincide exactamente con el `content_hash` de las señales actuales. Si la pantalla cambió, el color de la frase vieja se ignora y manda el programático hasta que llegue una frase nueva.

### El color de la ventana y los contadores

- En el documento de `/api/tmux`, el color de cada ventana es el **peor** de los colores de sus panes. El orden de severidad es: rojo (0), ámbar (`ambar`, 1), verde (2), gris (3); `worst` toma el mínimo. Si una ventana no tuviera panes, el resultado es `gris`.
- Los contadores `counts` del documento arrancan en cero para los cuatro colores y suman uno por cada pane según su color final (`PaneView.light`). Las claves son `rojo`, `ambar`, `verde` y `gris`. La salida de texto de `mool tmux status` calcula los mismos contadores. En la herramienta MCP con `only_attention=true`, los contadores se recalculan sólo con los panes rojo y ámbar que quedan.

Fuente: `hub/tmux/signals.py` (`SignalTracker._evaluate`, `SignalTracker.update`), `hub/tmux/model.py` (`merge_light`, `severity`, `worst`, `PaneView.light`, `api_document`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService.document`), `hub/cli.py` (`cmd_tmux_status`), `hub/mcp_server.py` (`_get_tmux_overview`).

## 6. "Cambió hace X"

En cada barrido, `SignalTracker.update` calcula para cada pane una huella (hash) con **SHA-1** sobre el texto completo de la captura ya normalizada (`raw.content`: sin colores ni sugerencia gris): el resultado es un texto corto que cambia si cambia cualquier carácter de la pantalla capturada. Ese valor se guarda como `content_hash`.

Para cada pane (`<host>/<pane_id>`) se recuerda el último hash y el último momento de cambio (`changed_at`):

- **Primera vez que se ve el pane** (no estaba en el barrido anterior, o el proceso arrancó): `changed_at` se toma de `window_activity` de tmux (el momento de última actividad de la ventana); si ese valor es 0 o no existe, se usa `now`.
- **El hash cambió** respecto del barrido anterior: `changed_at = now`.
- **El hash es igual**: se conserva el `changed_at` anterior.

Si un pane desaparece en un barrido, se olvida: si vuelve a aparecer, se trata como primera vez. La API expone `changed_ago_s` como los segundos enteros desde `changed_at` hasta `now` (nunca negativo; si `changed_at` es 0, queda nulo). En la vista se muestra como "cambió hace X".

**Por qué un reloj o un spinner reinician el contador:** el hash se calcula sobre todo el texto capturado de las últimas `capture_lines` líneas (por defecto 300), antes de limpiar bordes o redactar (solo sin colores ni sugerencia gris). Si en pantalla hay un reloj que avanza o un spinner que gira, cada barrido captura un carácter distinto y el hash cambia; por lo tanto `changed_at` se pone en `now` una y otra vez. Eso reinicia los umbrales de 10 minutos (TRABADO o "sin salida") y hace que el pane vuelva a pedir frase cuando pasa el intervalo de su color (sección 9).

**Última actividad de una ventana:** en `api_document`, para cada ventana se miran los panes con `changed_ago_s` no nulo y se elige el de menor `changed_ago_s` (el cambio más reciente). Se publica como `last_activity`: `{key, command, changed_ago_s, phrase}`, con la frase de ese pane. Si ningún pane tiene `changed_ago_s`, queda en `null`.

Fuente: `hub/tmux/signals.py` (`SignalTracker.update`), `hub/tmux/model.py` (`_age`, `api_document`), `hub/tmux/service.py` (`TmuxService._apply_sweep`).

## 7. Cómo se arma el texto que va a Qwen

Antes de mandar una pantalla a un LLM se limpia, se redacta (se tapan secretos) y se corta por la cola. Para un pane privado no se arma contexto ni se hace ningún pedido.

### Captura, limpieza y tope de caracteres

El texto de partida es la captura normalizada (sección 2; en memoria). El orden es:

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
- Este mapeo se hace en el barrido local; los panes remotos no tienen agente mapeado (su agente queda en nulo). Los mensajes de agente sólo se leen para el host local y cuando el pane tiene un agente mapeado.

**Cómo se busca, en detalle** (verificado por el ORQ contra el código):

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

- **Denylist**: el archivo es `denylist_file` (por defecto `~/.moolmesh/privacy-denylist.txt`). Se lee línea por línea: se quitan espacios, se ignoran las líneas vacías y las que empiezan con `#` (comentario). Si el archivo no existe, la lista queda vacía. Un pane es **privado** si la ruta actual (`path`) contiene, en cualquier parte y sin distinguir mayúsculas, alguno de los términos de la lista (es una comparación de subtexto, no de carpeta exacta).
  - Si es privado: `project` queda vacío, se agrega el motivo `oculto por privacidad` y `private` queda en 1. En el refresco de frases no se llama al LLM ni se arma contexto: se guarda una **frase programática solo con metadatos** (`private_phrase`), sin nada de la pantalla:
    - el nombre es `Claude` si el pane está mapeado a una sesión de Claude, si no el comando;
    - si está ACTIVO: `<nombre> trabajando hace N min (contenido oculto por privacidad)`;
    - si está quieto y se conoce su último tramo activo: `<nombre> trabajó N min, quieto hace M min (contenido oculto por privacidad)`;
    - si no: `<nombre> quieto hace M min (contenido oculto por privacidad)` (minutos enteros, mínimo 1; M se cuenta desde el último cambio de pantalla);
    - si es una sesión de agente local mapeada, se agrega ` · X mensajes, Y herramientas`: conteos de esa sesión en `events.db` (solo lectura), nunca texto.
  La ubicación del pane privado queda vacía. `/api/tmux/pane` responde sólo `{key, private: true}`, sin líneas.
  - Lo que la denylist no cambia: el estado y el color programáticos, y los metadatos que sí se guardan en `tmux.db` (`path`, `title`, `command`, etc.). Tampoco impide que el pane aparezca en la lista.
- **`hide_project_names`**: está en la sección `[workspace]` de la configuración (no en `[tmux]`) y por defecto es `false`. Si está en `true`, el nombre de proyecto visible se enmascara: `masked_label` devuelve `hidden:` seguido de los primeros 16 caracteres hexadecimales de un SHA-256 del nombre (si el nombre no está vacío). Si está en `false`, se muestra el nombre de la última carpeta de `path`. Un pane privado ya tiene el proyecto vacío. Esto sólo tapa el nombre de proyecto; no tapa `path`, `title`, `command` ni el texto de la pantalla.
- **Qué no se manda nunca al LLM**: la captura cruda completa (sólo va la cola limpia, redactada y con tope); nada de un pane privado (no hay pedido); mensajes de una sesión de agente remota o no mapeada (sólo se leen sesiones locales mapeadas); la clave de la API; secretos sin redactar (todo texto de pantalla y de agente pasa por `redact` antes de salir). El resumen de señales que acompaña al pedido incluye `categoría`, `comando`, `estado`, `luz`, `motivos` y `ubicación`; no incluye `path`, `title` ni `project`.
- **La clave del LLM**: se lee en cada llamada con `read_key(key_file, key_var)`: archivo con formato `.env` (líneas `NOMBRE=valor`, `#` comenta, `export` opcional, comillas simples o dobles alrededor del valor, gana la última aparición). Si no hay archivo o variable, el pedido sale sin `Authorization`. Nunca se guarda en `config.toml` ni en `tmux.db`, ni se imprime en logs o errores.

Fuente: `hub/tmux/context.py` (`clean`, `build`, `tail_lines`, `AGENT_SECTION`), `hub/tmux/redact.py` (`redact`, `_PRIVATE_KEY_RE`, `_JWT_RE`, `_PROVIDER_KEY_RE`, `_BEARER_RE`, `_ENV_LINE_RE`, `_LONG_TOKEN_RE`, `REDACTED`), `hub/tmux/agents.py` (`load_claude_sessions`, `map_other_agents`, `provider_of`, `last_messages`, `session_counts`), `hub/tmux/signals.py` (`is_private`, `load_denylist`, `SignalTracker._evaluate`), `hub/config.py` (`masked_label`), `hub/tmux/llm.py` (`read_key`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `private_phrase`, `TmuxService._apply_sweep`, `TmuxService.pane_tail`).

## 8. El prompt literal

### Prompt de sistema de la frase por pane

```text
Recibís la pantalla de un pane de tmux. Respondé SOLO un objeto JSON con la forma {"frase": "...", "detalle": "...", "semaforo": "verde|ambar|rojo|gris", "motivo": "...", "categoria": "..."}, sin texto adicional ni bloque de código. La frase y el detalle van en español; respetá el formato y el tope de caracteres de la pista. La frase dice el dato concreto más importante del momento, nunca una frase genérica como "monitorea el sistema". El detalle resume los datos concretos que se ven: números, nombres de tests, último comando. No copies secretos, claves, tokens ni rutas largas. Usá semaforo "rojo" si necesita al usuario (permiso, pregunta o error), "ambar" si terminó y espera instrucción, "verde" si trabaja normalmente y "gris" si está inactivo. El campo opcional "categoria" es tu corrección de la categoría programática si la ves mal; debe ser una de: agente, monitor_sistema, monitor_flujo, servidor, shell_ejecutando, shell_inactiva, editor, ssh, otro; omitilo si está bien. Ejemplos: "CPU 34% · carga 2.1 · RAM 18/31G · 61°C · top: python", "4 roles: 1 activo, 3 quietos", "claude completó 3 pasos y espera permiso".
```

### Prompt de sistema del resumen por ventana

```text
Recibís las frases de los panes de una ventana de tmux. Respondé solo una línea en español, de como máximo 120 caracteres, que resuma qué está pasando en la ventana. No uses JSON, viñetas, comillas ni texto adicional. No inventes datos ni copies secretos o rutas largas.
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

El `<contexto>` es lo que devuelve `context.build` (sección 7).

Validación de la respuesta de la frase:

- Se hacen hasta **2 intentos** (`range(2)`): si la respuesta no sirve, se vuelve a pedir.
- Se busca el primer objeto JSON válido: se prueba desde cada aparición de `{` con el decodificador JSON de Python y se acepta el primero que sea un objeto (un `dict`, datos con llaves). Si no hay ninguno, el intento es inválido.
- Del objeto se exige: `semaforo` igual a uno de `rojo`, `ambar`, `verde`, `gris` (antes de comparar se pasa a minúsculas, se quitan espacios y se aceptan variantes: `ámbar`, `amarillo`, `amarilla`, `amber`, `yellow` → `ambar`; `grey`/`gray` → `gris`; `red` → `rojo`; `green` → `verde`); y `frase` de tipo texto, no vacía después de quitar espacios. Si falta o no cumple, el intento es inválido.
- `motivo` es opcional (por defecto `""`); si no es texto, se convierte a texto; se le quitan espacios al costado.
- `detalle` es opcional (por defecto `""`): datos concretos para el detalle del pane; se corta a **300 caracteres**.
- `categoria` es opcional: si es texto, se pasa a minúsculas y se le quitan espacios; sólo se acepta si es una de las nueve categorías válidas (si no, queda vacía). Es la corrección programática que se guarda en `llm_category` (sección 4).
- La frase se **corta** al tope de su categoría (tabla de arriba, entre 60 y 120 caracteres); no se rechaza una frase más larga, se recorta.
- **La salida también se redacta**: frase, detalle y motivo pasan por `redact()` antes de guardarse, por si el modelo copió un secreto.
- Si los 2 intentos fallan, devuelve una frase vacía con error `respuesta inválida del LLM`. Si el cliente no consigue ningún servidor, lanza `LLMUnavailable` (el planificador lo convierte en frase vacía con el texto del error).

Para el **resumen por ventana**, el mensaje de usuario es:

```text
Ventana: <window_name>
- <frase 1>
- <frase 2>
```

Se usan las frases no vacías de los panes de la ventana; si no hay ninguna, no se llama al LLM y se devuelve error `sin frases de pane`.

Validación del resumen:

- Se parte la respuesta en líneas, se quitan espacios y líneas vacías, y se descartan las que empiezan con bloque de código (tres comillas invertidas).
- Se toma la primera línea; si empieza con `- ` o `* `, se le quita ese prefijo.
- Se corta a los primeros **120 caracteres**.
- Si queda vacía, devuelve error `respuesta inválida del LLM` (no hay reintento para el resumen).
- No se pide JSON para el resumen; el pedido es una línea de texto.

El cliente LLM manda siempre `max_tokens` **200** (valor por defecto de `complete`), `temperature` **0.2**, `stream` en `false` y `chat_template_kwargs: {"enable_thinking": false}`. El endpoint es la URL del servidor sin `/` final seguida de `/chat/completions`.

Fuente: `hub/tmux/llm.py` (`SYSTEM_PANE`, `SYSTEM_SUMMARY`, `CATEGORY_LIMITS`, `KIND_HINTS`, `_normal_light`, `_llm_category`, `phrase_for_pane`, `_first_json_object`, `_validated_phrase`, `_one_line`, `summary_for_window`, `QwenClient.complete`), `hub/tmux/service.py` (`TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService.refresh_phrases`).

## 9. El escalonado de pedidos a Qwen

### Servidores y orden (failover)

Los servidores salen de `[[tmux.llm_servers]]`, en el orden de la configuración. Cada uno tiene `name`, `url`, `model`, `key_file` y `key_var`. `QwenClient.complete` recorre los servidores en ese orden y prueba el primero; si falla, pasa al siguiente (failover):

- Como máximo `max_per_server` pedidos simultáneos por servidor (por defecto **2**). Se controla con un contador de lugares por servidor en el cliente; también el planificador limita sus trabajos de frases a `max_per_server × cantidad de servidores`.
- Por cada intento: espera un lugar, suma 1 a los pedidos en vuelo, registra el intento para la tasa por minuto, lee la clave en ese momento y hace un `POST` a `<url sin / final>/chat/completions` con tiempo máximo **120 segundos** (valor por defecto del cliente; el servicio no lo cambia). Si hay clave, manda `Authorization: Bearer <clave>`.
- Se considera falla: error de red, timeout, respuesta con código distinto de **200**, JSON inválido, o contenido vacío o que no sea texto. Se anota el estado del servidor (`ok` falso y `last_error` con el motivo: `timeout`, `error de red`, `HTTP <código>`, `JSON inválido`, `respuesta inválida`) y se sigue con el próximo servidor.
- Si ninguno responde, se lanza `LLMUnavailable` con los motivos juntados (`servidor: motivo; ...`).
- `requests_per_min` cuenta los intentos hechos en los últimos **60 segundos** en todos los servidores (no sólo los exitosos). El estado que ve la API por servidor es `name`, `ok`, `inflight` (en vuelo ahora) y `last_error`.

### Qué panes se piden y cada cuánto según su color

El hilo de frases corre cada **5.0 segundos** (espera fija entre vueltas). En cada vuelta:

- Si no hay servidores LLM configurados, no hace nada (y tampoco genera resúmenes).
- Arma la lista de candidatos con todos los panes que tienen señales. Para cada uno guarda: `key`, el color programático (`sig.light`), su `content_hash`, la última frase guardada (si hay) y si es "rojo nuevo" (`sig.light == rojo` y no hay frase previa o la frase previa no tenía `light == rojo`).
- `Scheduler.due` decide si toca pedir:
  - si no hay frase previa: **sí** (siempre);
  - si el `content_hash` de la frase previa es igual al actual: **no** (nunca se vuelve a pedir la misma pantalla);
  - si el hash cambió: **sí**, sólo si pasó el intervalo mínimo desde `generated_at` de la última frase, según el color programático actual:

| Color actual | Intervalo mínimo |
|---|---|
| rojo | **20 segundos** |
| ámbar (`ambar`) | **60 segundos** |
| verde | **60 segundos** |
| gris | **300 segundos** (5 minutos) |

- Orden de prioridad del plan: primero los rojos nuevos (prioridad 0), después cualquier pane que no sea gris (prioridad 1), después los grises (prioridad 2). Dentro de la misma prioridad, primero la frase más vieja (`generated_at` menor; una frase inexistente cuenta como 0 y va antes).
- Antes de ejecutar se filtra la lista: si un pane tiene un reintento anotado para más adelante, no se incluye. La cantidad de panes que quedan en el plan se publica como `queue` en el estado del LLM.
- **Cuándo no se vuelve a pedir**: cuando no cambió el `content_hash`; cuando todavía no pasó el intervalo de su color; cuando está en espera de reintento por una falla reciente; cuando es un pane privado (se resuelve localmente con la frase programática de privacidad de la sección 7, sin armar contexto) o cuando es un `shell_inactiva` (se resuelve localmente con `shell · <ubicación>`, también sin LLM).

### Cómo se ejecuta cada pedido y qué pasa si falla

- Cada candidato es un trabajo en su propio hilo. Antes de ejecutarlo se duerme un tiempo aleatorio entre 0 y **2.0 segundos** (jitter, para no salir todos juntos).
- Para un pane no privado que no sea `shell_inactiva`: si es local y tiene agente mapeado se leen sus últimos mensajes; se arma el contexto (sección 7) y el resumen de señales; se llama a `phrase_for_pane`; al resultado se le pone `content_hash` igual al hash de las señales de ese momento. El texto de la frase se corta al tope de su categoría (sección 8) y su categoría corregida se guarda según la sección 4.
- Excepciones: si el planificador atrapa `LLMUnavailable`, arma una frase vacía con ese error; si atrapa cualquier otra excepción, registra el error en el log y arma una frase vacía con el texto de la excepción. Si lo que devuelve no es una frase, la reemplaza por error `respuesta inválida del LLM`.
- Con los resultados:
  - Si la frase viene con `error` y sin texto, se anota un reintento para ese pane a partir de `now + 60.0` segundos (`RETRY_AFTER`, fijo en el código). Si no, se limpia ese reintento.
  - Si la frase viene con error y sin texto pero había una frase anterior, se **conserva** la anterior (su texto, color, motivo, antigüedad, servidor y hash) y sólo se le guarda el `error` nuevo.
  - Se guarda la frase en `phrases` y en memoria.

### El resumen por ventana y su respaldo sin LLM

Después de procesar los resultados de frases, se actualizan las ventanas "tocadas" (aquellas donde terminó algún trabajo de frase):

- Se juntan todas las frases actuales de los panes de esa ventana (mismo host, sesión e id de ventana).
- `_summarize` llama a `summary_for_window` con el nombre de la ventana y los textos de las frases no vacías. Si devuelve texto, ése es el resumen y se guarda en `summaries` (clave `<host>/<session>/<window_id>`).
- Si el LLM no está disponible (`LLMUnavailable`), o no hay frases de panes, o la respuesta queda vacía, se usa el **respaldo sin LLM**: `fallback_summary` arma el texto con las señales de los panes de la ventana.
  - Para cada pane toma su par `(state, light)`. El texto de cada parte sale del color si es válido: rojo → `pide permiso`, ámbar → `espera instrucción`, verde → `trabajando`, gris → `inactivo`. Si el color no fuera válido, usa el estado: ESPERA → `pide permiso`, ACTIVO → `trabajando`, ERROR → `con error`, MUERTO → `muerto`, TRABADO → `trabado`, QUIETO → `inactivo`; si tampoco, `activo`.
  - Cuenta cuántos panes hay de cada etiqueta y las ordena: primero `pide permiso`, `con error`, `trabado`, `muerto`, `espera instrucción`, `trabajando`, `inactivo`; después el resto por orden alfabético.
  - El texto es `<N> pane: <conteo> <etiqueta>, ...` (si N es 1 dice `1 pane`, si no `N panes`). Si no hay panes, `sin panes`.
  - El resumen de respaldo se guarda con la hora actual (`generated_at = now`) y sin servidor.

Fuente: `hub/tmux/llm.py` (`QwenClient.complete`, `QwenClient.status`, `QwenClient.requests_per_min`, `LLMServer`, `fallback_summary`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.due`, `Scheduler.plan`, `Scheduler.run`), `hub/tmux/service.py` (`TmuxService.refresh_phrases`, `TmuxService._llm_job`, `TmuxService._summarize`, `TmuxService._resolve_category`, `TmuxService._phrases_loop`).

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
| `history_days` | `7` | Días que se guarda el historial de estados/colores. |
| `denylist_file` | `"~/.moolmesh/privacy-denylist.txt"` | Archivo con un término de privacidad por línea. |
| `dashboard_url` | `""` | Base para el enlace del agente en `/api/tmux`: se arma `<base>/?session=<session_id>`. Con vacío queda `/?session=<session_id>`. |
| `ssh_options` | `[]` | Argumentos extra de `ssh`, insertados antes del host (por ejemplo `["-p", "<puerto>"]`). |
| `llm_servers` | `[]` | Lista de servidores LLM en `[[tmux.llm_servers]]`, en orden de failover. Cada entrada tiene `name`, `url`, `model`, `key_file` y `key_var` (todos texto). Sin entradas no hay LLM. |

Validación: si un valor es inválido (tipo equivocado, número menor o igual a 0, etc.) se registra un aviso y se usa el valor por defecto. Si una entrada de `llm_servers` está mal formada, la lista entera queda vacía. Las claves por defecto no se escriben a `config.toml` si no cambian (la config sin tmux queda igual).

Fuera de `[tmux]`: `[workspace] hide_project_names` (por defecto `false`) enmascara el nombre de proyecto visible (sección 7).

### Constantes fijas en el código

- **Umbrales de estado** (`SignalTracker.__init__`): `stuck_after = 600` s (**10 min**), `silent_after = 600` s (**10 min**), `idle_agent_after = 7200` s (**120 min**, 2 h).
- **Ventanas de texto para detectar señales** (`bottom`): últimas **15 líneas no vacías** para espera y actividad; últimas **6 líneas no vacías** para error de shell.
- **Listas fijas**: `SHELLS` = `bash`, `zsh`, `sh`, `fish`, `dash`; `AGENT_COMMANDS` = `claude`, `opencode`, `codex`, `qwen`, `gemini`, `cursor-agent`, `pi`.
- **Colores**: orden de severidad `rojo` (0), `ambar` (1), `verde` (2), `gris` (3). El documento de API usa `version` **1**.
- **Intervalos mínimos por color** (`MIN_INTERVAL`): rojo **20** s, ámbar **60** s, verde **60** s, gris **300** s.
- **Ritmo del planificador**: reintento tras error `RETRY_AFTER = 60.0` s; jitter por trabajo entre 0 y **2.0** s; el hilo de frases espera **5.0** s entre vueltas; la poda se intenta cada **3600** s; `prune` usa **86400** s por día.
- **Cliente LLM** (`QwenClient`): timeout **120** s, `max_tokens` **200**, `temperature` **0.2**, `stream=False`, `chat_template_kwargs={"enable_thinking": False}`, ventana de `requests_per_min` de **60** s, endpoint `/chat/completions`. Hasta **2** intentos por frase en `phrase_for_pane`; los resúmenes no reintentan. El resumen se corta a **120** caracteres; la frase, al tope de su categoría (`CATEGORY_LIMITS`: entre 60 y 120, ver sección 8); el detalle, a **300** caracteres.
- **Categorías y procesos**: debajo de cada pane se miran hasta **20** nombres de procesos (`_MAX_PROCS`); se consideran intérpretes `bash`, `sh`, `zsh`, `python`, `python3`, `node`; `ps` local tiene timeout **10** s. Los límites de caracteres de frase y las listas de detección de categorías están en la sección 4 y en la tabla de la sección 8. El mapeo probable de agentes y sus cachés se detallan en la sección 7.
- **Panel en vivo** (`activity.py`): `NOW_ACTIVE_S = 60` s (cambio reciente), `NOW_MAX = 12` entradas en “Ahora”, `FEED_WINDOW_S = 30 * 60` s (1800 s sin `since`), `FEED_MAX = 60` entradas en “Actividad”, `LABEL_WORDS = 6` palabras para el rótulo; el panel de la página sondea cada **5.0** s.
- **Colector**: timeout de `list-panes` local **10** s; timeout de cada `capture-pane` local **10** s; timeout total de `ssh` **20** s; `ConnectTimeout=5` y `BatchMode=yes`; el script remoto antepone `/opt/homebrew/bin:/usr/local/bin` al `PATH` y corre `ps -eo pid=,ppid=,comm=,args=` (marker `@@MOOL-PROCS@@`).
- **Limpieza y redacción**: espacios de **3** o más se vuelven **2**; la regla de cadenas largas empieza en **32** caracteres; `Bearer` exige **8** caracteres; tokens `sk-` **16**, `gh*_`/`github_pat_` **20**, `xox?-` **10**, `AKIA` **16**; sufijo de hash de proyecto `hidden:` + **16** caracteres hexadecimales; cola de `/api/tmux/pane` de **40** líneas.
- **Base**: permisos `0600`; historial con retención por defecto en `history_days` (configurable; ver tabla).

Fuente: `hub/config.py` (`HubConfig`, `_tmux_positive_float`, `_tmux_positive_int`, `_tmux_str_list`, `_tmux_llm_servers`, `masked_label`), `hub/tmux/signals.py` (`SignalTracker.__init__`, `bottom`, `SHELLS`, `AGENT_COMMANDS`), `hub/tmux/model.py` (`LIGHTS`, `merge_light`, `severity`, `worst`, `api_document`), `hub/tmux/scheduler.py` (`MIN_INTERVAL`, `Scheduler.__init__`, `Scheduler.due`), `hub/tmux/service.py` (`RETRY_AFTER`, `TmuxService.refresh_phrases`, `TmuxService._phrases_loop`), `hub/tmux/llm.py` (`QwenClient.__init__`, `QwenClient.complete`, `phrase_for_pane`, `_validated_phrase`, `_one_line`, `CATEGORY_LIMITS`), `hub/tmux/collector.py` (`collect_local`, `collect_remote`, `remote_script`, `descendant_procs`, `_MAX_PROCS`, `_INTERPRETERS`, `_local_ps`), `hub/tmux/activity.py` (`activity_document`, `NOW_ACTIVE_S`, `NOW_MAX`, `FEED_WINDOW_S`, `FEED_MAX`, `LABEL_WORDS`), `hub/tmux/context.py` (`clean`, `build`), `hub/tmux/redact.py` (`redact`), `hub/tmux/store.py` (`TmuxStore.__init__`, `prune`), `hub/tmux/service.py` (`TmuxService.pane_tail`), `hub/dashboard/static/tmux.html` (`POLL_MS`).

## 11. Dónde verlo

### La vista `/tmux`

El dashboard sirve `hub/dashboard/static/tmux.html` en `/tmux` cuando `[tmux] enabled = true`; si no está encendido, esa ruta y las de API responden 404. La página consume `/api/tmux`, `/api/tmux/pane` y `/api/tmux/activity`. Los panes se muestran con la forma de su categoría (sección 4) y hay una barra lateral fija con el panel en vivo.

### El panel en vivo (la barra de la derecha)

- **Forma:** barra vertical fija a la derecha (`position: fixed`, `right: 0`, `top: 0`, `bottom: 0`), de **320 px** de ancho y alto completo, con scroll interno propio; el área principal deja el margen a la derecha. Tiene un botón para colapsarla a una franja de **28 px** con otro botón para abrir; el estado de colapsada se guarda en `localStorage`. En pantallas angostas (**menos de 900 px**) se convierte en un cajón cerrado por defecto que se abre con el botón flotante **“En vivo”**.
- **“Ahora” (arriba):** lista los panes en estado `ACTIVO` o que cambiaron hace menos de **60 segundos**, ordenados por `changed_ago_s` ascendente, hasta **12** entradas. Cada una muestra: `hace X` · punto de color · `host · tmux_id · ventana` · rótulo. El rótulo son las primeras **6 palabras** de la frase (o el comando si no hay frase); en un pane privado es `oculto por privacidad`. Campos del JSON: `key`, `host`, `tmux_id`, `window`, `light`, `state`, `changed_ago_s`, `label`.
- **“Actividad” (abajo):** lista las filas de `history` con `ts > since` (si no se pasa `since`, las últimas **30 minutos**), sólo de panes que todavía existen en `views`, las más nuevas primero, hasta **60** entradas. Cada una muestra: `hace X` · punto de color · `host · tmux_id · ventana` · rótulo. Campos: `ts`, `ago_s`, `key`, `host`, `tmux_id`, `window`, `light`, `state`, `label`.
- **Rótulos de “Actividad”:** se miran el estado nuevo y la fila anterior del mismo pane en el historial: si el estado nuevo es `ACTIVO` → `pasó a trabajando`; `ESPERA` → `pide permiso`; `ERROR` → `error al final`; `TRABADO` → `sin cambios hace rato`; `MUERTO` → `proceso terminado`; si el anterior era `ACTIVO` y el nuevo `QUIETO` → `terminó`; para cualquier otro caso → `pasó a <estado en minúscula>`. En un pane privado siempre es `oculto por privacidad`. No se guarda ni se muestra texto de pantalla: sólo la frase ya redactada (o el comando) y estos rótulos fijos.
- **Actualización:** la página pide `GET /api/tmux/activity` cada **5.0 segundos**. La primera vez sin `since`; después con `since` igual al `ts` más nuevo que ya tiene. Las entradas nuevas se agregan al feed en memoria sin repetir por `ts`+`key` y se conservan como mucho las **60** más nuevas.
- **Clic en una entrada:** busca la tarjeta del pane por su `key`. Si no existe, no hace nada. Si existe, abre los acordeones de su host y su sesión si estaban cerrados, desplaza la página hasta la tarjeta (`scrollIntoView`) y la resalta unos **2 segundos** con un borde/halo que se desvanece (clase `pane-flash`).

Fuente: `hub/tmux/activity.py` (`activity_document`, `_view_label`, `_feed_label`, constantes `NOW_ACTIVE_S`, `NOW_MAX`, `FEED_WINDOW_S`, `FEED_MAX`, `LABEL_WORDS`, `PRIVATE_LABEL`), `hub/tmux/store.py` (`load_history`), `hub/dashboard/static/tmux.html` (`applySidePanel`, `renderSideEntry`, `mergeActivityFeed`, `pollActivity`, `focusPaneFromActivity`).

### La API `/api/tmux`

`GET /api/tmux` devuelve el documento JSON de la versión 1 con esta forma: `version`, `generated_at` (segundos epoch), `counts` (`rojo`, `ambar`, `verde`, `gris`), `llm` (`servers`, `queue`, `requests_per_min`) y `hosts`. Cada host tiene `host`, `local`, `status`, `error`, `scanned_at` y `sessions`; cada sesión tiene `name` y `windows`; cada ventana tiene `index`, `name`, `id`, `light`, `summary`, `summary_age_s`, `last_activity` y `panes`. Cada pane tiene `key`, `pane_id`, `index`, `tmux_id`, `top`, `left`, `command`, `category`, `project`, `location`, `detail`, `state`, `light`, `reasons`, `changed_ago_s`, `phrase`, `phrase_age_s`, `phrase_error`, `private` y `agent` (o nulo; si hay, `provider`, `session_id`, `name`, `status`, `confidence`, `last_event_ago_s`, `url`).

- `summary` y `summary_age_s` salen del resumen guardado de la ventana; si no hay resumen, quedan vacío y nulo.
- `last_activity` es el pane que cambió más recientemente (ver sección 6) o nulo.
- `location` la calcula `hub/tmux/location.py` (sección 4), `category` sale de la categoría del pane (sección 4) y `detail` lo devuelve el LLM junto con la frase (sección 8).
- `agent.confidence` es `exacto` (Claude por su registro) o `probable` (otros proveedores por carpeta y actividad; sección 7); `agent.last_event_ago_s` son los segundos desde el último evento conocido de esa sesión, o nulo si no se conoce. `agent.url` se arma con `dashboard_url` y `/?session=<session_id>`.
- Cada pane trae `tmux_id` (`ventana.pane`, el número real de tmux), `top` y `left` (su posición en la ventana, sólo como dato de posición). Las ventanas van por índice y los panes por su índice de tmux (`pane_index`, 0, 1, 2…), no por su posición en pantalla.
- La API no incluye texto de pantalla. `/api/tmux/pane?key=<host>/<pane_id>` devuelve `{"key": ..., "lines": [...]}` con las últimas **40** líneas limpias y redactadas de la captura en memoria; si el pane es privado devuelve `{"key": ..., "private": true}` sin líneas; si no existe, `{"key": ..., "error": "pane desconocido"}`. El servidor autónomo responde siempre 200 con JSON; el de dashboard sigue sus propias rutas.

### La API `/api/tmux/activity`

`GET /api/tmux/activity?since=<epoch>` devuelve el documento de actividad (versión 1): `version`, `generated_at` (epoch), `now` y `feed`. `since` es opcional; si falta o no es un número válido, se ignora (se comporta como si no estuviera y el feed usa los últimos 30 minutos). `now` y `feed` tienen la forma y las reglas del panel en vivo (arriba). No incluye texto de pantalla.

La ruta existe en el servidor autónomo y en el dashboard cuando `[tmux] enabled = true` (si no, 404, igual que `/api/tmux`). Lee las vistas actuales con `load_views()` y el historial con `load_history()` del store; para encontrar el estado anterior de cada transición mira las filas previas del historial.

### `mool tmux status [--json]`

- Si `~/.moolmesh/tmux.db` no existe, o existe pero no tiene ni hosts ni vistas guardadas, hace un barrido local único: `collect_local` con el nombre de esta máquina, mapea sesiones de Claude y aplica la denylist. No escribe en la base, no consulta hosts remotos y no llama al LLM; las frases quedan vacías.
- Si la base ya tiene datos, lee las vistas y los resúmenes guardados.
- Sin `--json`: imprime una línea por host con estado distinto de `ok` (`host: estado` y, si hay, el error); una línea por pane ordenada por host, sesión, ventana e índice con el punto de color (`🔴`, `🟡`, `🟢`, `⚪`), el color, el estado, `host sesión:ventana.pane`, comando, `[proyecto]`, el texto de la frase (o si no hay, los motivos separados por coma) y la antigüedad de la última captura en `s`/`m`/`h`/`d`; al final, los contadores `rojo: N  ambar: N  verde: N  gris: N`.
- Con `--json`: imprime el mismo documento que `/api/tmux` con `api_document`, en JSON indentado y UTF-8; en `llm` va `{}` (no se consulta el estado del cliente LLM).

### `mool tmux serve [--host H] [--port P]`

Levanta un servidor HTTP sólo de tmux (sin los demás watchers del daemon), por defecto en `localhost` y puerto `5201`. Arranca el servicio de tmux y expone:

- `GET /` → redirección 302 a `/tmux`.
- `GET /tmux` → la página estática `tmux.html`.
- `GET /api/tmux` → el documento JSON.
- `GET /api/tmux/activity?since=...` → el documento de actividad (el `since` es opcional; inválido se ignora).
- `GET /api/tmux/pane?key=...` → la cola redactada (o el aviso de privacidad / pane desconocido).
- `GET /health` → `{"status": "healthy", "mode": "tmux-only", "version": <versión instalada>}`.
- Cualquier otra ruta → 404. Los JSON llevan `Content-Type: application/json; charset=utf-8` y `Access-Control-Allow-Origin: *`; el HTML, `text/html; charset=utf-8`.

Atiende `SIGINT` y `SIGTERM`: cierra el servidor y detiene los hilos del servicio.

### La herramienta MCP

`get_tmux_overview(only_attention: bool = False)` lee la última foto guardada en `~/.moolmesh/tmux.db` en modo sólo lectura. No ejecuta tmux, no llama al LLM y nunca incluye texto de pantalla. Devuelve el documento `/api/tmux` (con `llm` vacío: servidores `[]`, cola 0 y pedidos por minuto 0). Detalles:

- Si la base no existe, devuelve `version` 1, `hosts` vacío, contadores en cero y la nota: `tmux observer has no data yet: enable [tmux] in config.toml or run mool tmux serve`.
- Si la base está ilegible, devuelve `version` 1, `hosts` vacío, contadores en cero y `error: "tmux observer database is unreadable"`.
- Con `only_attention=true` deja sólo panes de color rojo y ámbar, elimina ventanas y sesiones que quedan vacías (los hosts se conservan) y recalcula los contadores con los panes que quedan.
- Si el proceso MCP está desactualizado respecto de la versión instalada, la respuesta agrega la clave `stale_server`.

Fuente: `hub/dashboard/server.py` (`DashboardServer.__init__`, `DashboardServer._make_handler` y rutas `/tmux`, `/api/tmux`, `/api/tmux/activity`, `/api/tmux/pane`), `hub/tmux/http.py` (`serve`, `_handler_for`, `activity_payload`, `parse_since`), `hub/cli.py` (`cmd_tmux_status`, `cmd_tmux_serve`, `_tmux_status_needs_sweep`, `_tmux_age`), `hub/tmux/service.py` (`TmuxService.document`, `TmuxService.pane_tail`), `hub/tmux/model.py` (`api_document`), `hub/mcp_server.py` (`_get_tmux_overview`, `get_tmux_overview`), `hub/tmux/context.py` (`tail_lines`), `hub/tmux/activity.py` (`activity_document`).
