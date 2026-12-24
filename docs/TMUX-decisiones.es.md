# Observador de tmux: hoja de decisiones del semáforo y la atención

> Documento de trabajo para decidir. Describe **la lógica tal como está hoy** en el código (`hub/tmux/attention.py`, `signals.py`, `category.py`, `service.py`, `activity.py`) y propone cómo hacerla genérica. No cambia nada por sí mismo. Referencia completa: [`TMUX.es.md`](TMUX.es.md).

Cada pane tiene dos ejes: **actividad** (trabajando / quieto / muerto) y **atención** (te necesita / para revisar / nada). El color sale de combinarlos: rojo si te necesita; si no, verde si trabaja; si no, ámbar si es para revisar; si no, gris.

Tiempos con S = intervalo de barrido local (`[tmux] local_interval`, por defecto 5 s). Los umbrales escalan con S y tienen un piso.

## 1. Tabla de decisiones

| Estado o evento | Qué lo dispara | Umbral | Qué lo apaga | Dónde se ve | Tipo |
|---|---|---|---|---|---|
| **Trabajando** (verde) | 1) Claude con registro local en `busy` o `shell`; 2) un evento nuevo de la sesión en moolmesh; 3) cambia la pantalla (huella sin spinners, relojes ni contadores) o está la marca `esc to interrupt` | Entra al instante | Pasan `green_exit` sin señales; si el registro de Claude dice `idle`, sale al instante | Pane, punto de la pestaña, contador "trabajando", "Ahora", historial ("empezó a trabajar") | Genérica (el punto 1 solo existe para Claude Code local) |
| **Quieto** (gris) | Ninguna señal de actividad | `green_exit` = máx(24·S, 120 s) = **2 min** | Una señal de actividad | Pane, contador "quietos" | Genérica |
| **Muerto** | El proceso del pane terminó (`pane_dead`) | — | El pane revive o se cierra | Pane en rojo | Genérica |
| **Te necesita: pide permiso** (rojo) | Las últimas 15 líneas contienen `Permission required`, `Allow once`, `Allow always`, `Do you want to`, `(y/n)`, `[y/N]` o `[Y/n]` | Al instante | Desaparece el texto | Pane, `🔴 n` y borde rojo de la pestaña, contador, "Ahora", historial, filtro de atención; nunca se esconde, ni silenciado | Semi-genérica: frases en inglés de Claude Code y de instaladores |
| **Te necesita: trabado** | La marca de trabajo sigue en pantalla sin cambios de huella ni eventos (no aplica a Claude con registro) | `stuck` = máx(120·S, 600 s) = **10 min** | Vuelve el progreso | Igual que arriba | Genérica |
| **Te necesita: error al final** | Shell con `Traceback`, `…Error:`, `error:`, `FAILED`, `command not found` o `Segmentation fault` en las últimas 6 líneas | Rojo durante `error_red` = máx(120·S, 600 s) = **10 min**; después pasa a "para revisar" | Cambia la pantalla o vuelve a trabajar | Igual que arriba | Genérica (las reglas son de shells en inglés) |
| **Para revisar** (ámbar) | Se vio la transición **trabajando → quieto** en un pane `agente` o `shell_ejecutando`, o un error que ya no es rojo | Ámbar y gris esperan `color_entry` = máx(2·S, 10 s) para no parpadear | "Visto" (abajo) o vence a las **8 h** (`review_expires`) | Pane, `🟡 n` en la pestaña, contador, título del navegador `(n)`, favicon, filtro de atención | **Supone un flujo concreto**: que cada turno terminado de un agente merece que lo mires |
| **Visto** | Automático: el pane está activo, su ventana activa, la sesión con un cliente adjunto y el cliente tuvo actividad después del "terminó". Manual: "marcar visto" o "marcar todo visto". También: escribir en la caja | Al instante (sin `color_entry`) | Un "terminó" nuevo | Ámbar → gris; historial ("visto") | Genérica en tmux. Mirar solo desde la web no cuenta como visto: hay que usar el botón |
| **✍️ tú escribiendo** | Cambia el texto de la caja de entrada entre dos barridos (Claude: línea `❯` sin la sugerencia gris; OpenCode: la caja `┃` sobre el borde `╹▀`). El texto no sale del proceso, solo una huella | Deja de contar tras `typing_idle` = máx(3·S, 15 s) sin cambios | Deja de escribir o envía | Chip en el pane, "Ahora", historial; cuenta como visto | Semi-genérica: depende de la forma de la pantalla de cada agente (hoy, Claude y OpenCode) |
| **📨 recibió indicación** | Un mensaje humano nuevo en la sesión mapeada (events.db). Respaldo: la caja se vacía y el agente arranca a trabajar | "Tuya" si hubo "escribiendo" en los 30 s previos; si no, "automática". Se colapsa si llega otra en menos de 10 s | — (es un evento) | Historial (chip "indicaciones"); no cuenta como atención | Genérica; "automática" tiene sentido sobre todo si otros procesos mandan texto a los panes |
| **Frase de Qwen** | Cambia la frase de un pane (sin contar la hora) | Como máximo una cada 150 s por pane | — | Historial; texto del pane | Configurable: solo con servidores LLM configurados |
| **Gris** | Todo lo demás: shells inactivas, monitores y servidores quietos, agentes quietos sin un "terminó" visto (por ejemplo, al reiniciar el servicio) | — | — | Pane | Genérica |

**Categorías** (deciden quién puede quedar "para revisar"): `agente` si el comando o un proceso hijo es claude, opencode, codex, qwen, gemini, cursor-agent, pi o antigravity; `monitor_sistema` (htop, btop, top, nvtop…); `monitor_flujo` si el nombre contiene `monitor`, `vigia`, `status`, `estado`, `dashboard` o `watch`; `servidor` (tail, journalctl, uvicorn, node, nombres con `log`/`serve`/`daemon`); editor; ssh; shell inactiva o ejecutando. Qwen puede corregir la categoría.
Las palabras `vigia` y `estado` **suponen un flujo concreto**: nombres de scripts en español de una estación en particular.

**Qué es configurable hoy:** `[tmux] local_interval` (escala todos los umbrales), `muted` (silenciar pestañas), `feed_hours` (24), `history_days` (7), `denylist_file`, `hide_project_names`, los servidores LLM, y por pestaña 🔕 y el orden. **No son configurables:** `green_exit`, `stuck`, `error_red`, `review_expires`, las categorías que pueden quedar en ámbar ni las frases de permiso y de error.

## 2. El caso "esperando instrucción"

**Hoy, sí:** todo agente que **se vio** trabajar y quedó quieto 2 min queda en ámbar hasta que lo mires, lo marques o pasen 8 h. Un agente que ya estaba quieto cuando arrancó el servicio queda gris.

**Medición en una máquina real** (77 panes; solo conteos):
- **Ahora:** 13 en ámbar. 11 son agentes (5 de Claude con registro y 6 de OpenCode mapeados como probables), 1 es una shell que terminó un comando y 1 es un error viejo de shell. Terminaron hace entre 0 y 72 min. 12 de los 13 están en ventanas de 4 a 6 panes, es decir, equipos de agentes.
- **Últimas 3 h:** 41 entradas a ámbar en el historial y 32 indicaciones recibidas: 13 tuyas y 19 automáticas.
- **Últimas 24 h:** 16 "visto", 14 automáticos desde tmux y 2 con el botón.

**Lectura:** la mayoría de los ámbar son turnos de agentes coordinados por otros agentes. Ese "terminó" lo procesa otro agente, no la persona. Para quien supervisa a mano, el ámbar es útil; para una estación orquestada, es ruido.

**Alternativas** (combinables):

| # | Regla | Pro | Contra |
|---|---|---|---|
| A | Ámbar solo si la última indicación fue **tuya** (las automáticas terminan en gris) | Ataca justo el caso orquestado; usa una señal que ya existe | Si un orquestador nunca se mira, nadie se entera de que terminó |
| B | Ámbar solo si el turno duró más de X (p. ej. 2 min) o hubo eventos de edición de archivos o de tests | Los turnos triviales no molestan | Más estado; "duró" depende del mapeo a moolmesh |
| C | **Rol por pane** o pestaña (`supervisado`, `orquestado`, `silencioso`), por config o por un botón | Explícito y predecible | Hay que configurarlo; un rol más que explicar |
| D | Ámbar que **vence antes** (p. ej. 15–30 min) | Trivial de implementar | Se pierde el "terminó de anoche" |
| E | Ámbar agrupado por pestaña: un solo `🟡` por pestaña con "n terminaron", sin pintar cada pane | Menos ruido visual | La información por pane queda en segundo plano |

Recomendación para discutir: **A + C**. Por defecto vale A, y el rol permite forzar "supervisado" (todo turno es ámbar) o "silencioso" (nunca ámbar). D, como valor configurable.

## 3. Propuesta de onboarding (versión pública)

**Perfiles** (una clave `[tmux] profile`, cada uno con valores que se pueden pisar uno por uno):

| Perfil | Ámbar al terminar | Rojo | Indicaciones y frases | Para quién |
|---|---|---|---|---|
| `supervisor` | Todo turno de agente; vence a las 8 h | Todas las reglas | Sí | Quien trabaja con pocos agentes y los mira de a uno |
| `orquestado` (por defecto propuesto) | Solo si la indicación fue tuya (alternativa A); vence a la 1 h | Todas las reglas | Sí | Equipos de agentes que se coordinan solos |
| `solo-alertas` | Nunca | Permisos, muertos, trabados y errores | No (solo historial de estado) | Quien quiere enterarse solo cuando algo se rompe |
| `silencioso` | Nunca | Solo permisos | No; sin LLM | Máquinas compartidas o con datos sensibles |

**Preguntas en `mool tmux init`** (o en la primera visita a `/tmux`, con un aviso que se cierra):
1. ¿Usás agentes que se mandan trabajo entre ellos? (sí → `orquestado`; no → `supervisor`)
2. ¿Querés enterarte cuando un agente termina, o solo cuando algo te necesita? (lo segundo → `solo-alertas`)
3. ¿Tenés un servidor LLM local para las frases? (no → todo programático, sin frases)
4. ¿Hay proyectos que no deban verse ni salir de la máquina? (→ `denylist_file`, `hide_project_names`)
5. ¿Hosts remotos por SSH? (→ `hosts`)

**Valores por defecto propuestos:** `profile = "orquestado"`; `local_interval = 5`; la denylist vacía pero creada con un comentario que explica para qué sirve; `hide_project_names = false`; sin servidores LLM (el observador funciona solo con reglas); y las palabras de las categorías en inglés y en español, extensibles por config (`[tmux] flow_words`).

## 4. Preguntas abiertas

1. ¿Te sirve el ámbar por cada turno terminado, o preferís la alternativa A (solo cuando la indicación fue tuya)?
2. ¿Asignarías roles por pestaña (orquestado, supervisado, silencioso), o alcanza con la regla A?
3. ¿Cuánto debería durar un ámbar sin mirar: 8 h, 1 h, 30 min?
4. ¿Mirar el pane desde la web debería contar como "visto" por sí solo, por ejemplo al abrir su popover?
5. ¿Una indicación "automática" (de otro agente) debería verse en el historial por defecto, o solo con el chip encendido?
6. Para la versión pública, ¿el perfil por defecto es `orquestado` o `supervisor`?
7. ¿Las frases de permiso deberían ser una lista configurable, para agentes que no usan las de Claude Code?
