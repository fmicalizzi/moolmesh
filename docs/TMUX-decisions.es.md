# Observador de tmux: hoja de decisiones del semáforo y la atención

English: [TMUX-decisions.md](TMUX-decisions.md)

> Hoja de decisiones. Las preguntas de la primera versión se cerraron el 2026-12-24 (sección 4). Describe **la lógica tal como está hoy** en el código (`hub/tmux/attention.py`, `signals.py`, `category.py`, `service.py`, `activity.py`) y propone cómo hacerla genérica. No cambia nada por sí mismo. Referencia completa: [`TMUX.es.md`](TMUX.es.md).

Cada pane tiene dos ejes: **actividad** (trabajando / quieto / muerto) y **atención** (te necesita / para revisar / nada). El color sale de combinarlos: rojo si te necesita; si no, verde si trabaja; si no, ámbar si es para revisar; si no, gris.

Tiempos con S = intervalo de barrido local (`[tmux] local_interval`, por defecto 5 s). Los umbrales escalan con S y tienen un piso.

## 1. Tabla de decisiones

| Estado o evento | Qué lo dispara | Umbral | Qué lo apaga | Dónde se ve | Tipo |
|---|---|---|---|---|---|
| **Trabajando** (verde) | 1) Claude con registro local en `busy` o `shell`; 2) un evento nuevo de la sesión en moolmesh; 3) cambia la pantalla (huella sin spinners, relojes ni contadores) o está la marca `esc to interrupt` | Entra al instante | Pasan `green_exit` sin señales; si el registro de Claude dice `idle`, sale al instante | Pane, punto de la pestaña, contador "trabajando", "Ahora", historial ("empezó a trabajar") | Genérica (el punto 1 solo existe para Claude Code local) |
| **Quieto** (gris) | Ninguna señal de actividad | `green_exit` = máx(24·S, 120 s) = **2 min** | Una señal de actividad | Pane, contador "quietos" | Genérica |
| **Muerto** | El proceso del pane terminó (`pane_dead`) | — | El pane revive o se cierra | Pane en rojo | Genérica |
| **Te necesita: pide permiso** (rojo) | Las últimas 15 líneas contienen `(y/n)`, `[y/N]` o `[Y/n]` (en cualquier pane), o las frases de permiso del agente detectado (`needs_you` del registro de patrones; para Claude y OpenCode, `Permission required`, `Allow once`, `Allow always`, `Do you want to`) | Al instante | Desaparece el texto | Pane, `🔴 n` y borde rojo de la pestaña, contador, "Ahora", historial, filtro de atención; nunca se esconde, ni silenciado | Configurable: `~/.moolmesh/tmux-patterns.toml` |
| **Te necesita: te hizo una pregunta** (rojo) | Un agente quieto cuyo último mensaje, posterior a tu último mensaje en la sesión, termina con una pregunta: en el **último párrafo** hay opciones numeradas con una pregunta, una frase de decisión ("¿autorizo…", "¿querés que…", "should I…") o un "?" final. Una pregunta retórica a mitad del texto no cuenta. Si la indicación anterior fue automática, igual es rojo | Al instante (los turnos se releen cada 15 s) | "Visto" o una indicación nueva | Igual que "pide permiso" | Configurable: `[question]` del registro de patrones. En la duda, rojo; la confirmación con el LLM queda pendiente |
| **Te necesita: trabado** | La marca de trabajo sigue en pantalla sin cambios de huella ni eventos (no aplica a Claude con registro) | `stuck` = máx(120·S, 600 s) = **10 min** | Vuelve el progreso | Igual que arriba | Genérica |
| **Te necesita: error al final** | Shell (o agente con reglas `error`) con `Traceback`, `…Error:`, `error:`, `FAILED`, `command not found` o `Segmentation fault` en las últimas 6 líneas | Rojo durante `error_red` = máx(120·S, 600 s) = **10 min**; después pasa a "para revisar" | Cambia la pantalla o vuelve a trabajar | Igual que arriba | Genérica (las reglas son de shells en inglés) |
| **Para revisar** (ámbar) | Se vio la transición **trabajando → quieto** en un pane `agente` o `shell_ejecutando` y la última indicación fue **tuya o de origen desconocido** (regla A), o un error que ya no es rojo. Si fue **automática**, queda gris (sigue en el historial). El rol `@mool-role` la pisa | Ámbar y gris esperan `color_entry` = máx(2·S, 10 s) para no parpadear | "Visto" (abajo) o vence a la **1 h** (`[tmux] review_expires_minutes`) | Pane, `🟡 n` en la pestaña, contador, título del navegador `(n)`, favicon, filtro de atención | Genérica. Los pendientes se guardan en `tmux_review` (tmux.db) y sobreviven a un reinicio |
| **Visto** | Automático: el pane está activo, su ventana activa, la sesión con un cliente adjunto y el cliente tuvo actividad después del "terminó". Manual: "marcar visto", "marcar todo visto" o abrir el popover del pane en la web. También: escribir en la caja | Al instante (sin `color_entry`) | Un "terminó" nuevo | Ámbar → gris; historial ("visto") | Genérica |
| **✍️ tú escribiendo** | Cambia el texto de la caja de entrada entre dos barridos (Claude: línea `❯` sin la sugerencia gris; OpenCode: la caja `┃` sobre el borde `╹▀`). El texto no sale del proceso, solo una huella | Deja de contar tras `typing_idle` = máx(3·S, 15 s) sin cambios | Deja de escribir o envía | Chip en el pane, "Ahora", historial; cuenta como visto | Semi-genérica: depende de la forma de la pantalla de cada agente (hoy, Claude y OpenCode) |
| **📨 recibió indicación** | Un mensaje humano nuevo en la sesión mapeada (events.db). Respaldo: la caja se vacía y el agente arranca a trabajar | "Tuya" si hubo "escribiendo" en los 30 s previos; si no, "automática". Se colapsa si llega otra en menos de 10 s | — (es un evento) | Historial (chip "indicaciones"); no cuenta como atención | Genérica; "automática" tiene sentido sobre todo si otros procesos mandan texto a los panes |
| **Frase de Qwen** | Cambia la frase de un pane (sin contar la hora) | Como máximo una cada 150 s por pane | — | Historial; texto del pane | Configurable: solo con servidores LLM configurados |
| **Gris** | Todo lo demás: shells inactivas, monitores y servidores quietos, agentes quietos sin un "terminó" visto (por ejemplo, al reiniciar el servicio) | — | — | Pane | Genérica |

**Categorías** (deciden quién puede quedar "para revisar"): `agente` si el comando, un proceso hijo o los argumentos de un hijo (`node …/codex`) coinciden con un agente del registro (claude, opencode, codex, gemini, qwen, pi, cursor-agent, agy/antigravity); `monitor_sistema` (htop, btop, top, nvtop…); `monitor_flujo` si el nombre contiene `monitor`, `status`, `dashboard` o `watch`; `servidor` (tail, journalctl, uvicorn, node, nombres con `log`/`serve`/`daemon`); editor; ssh; shell inactiva o ejecutando. Qwen puede corregir la categoría. Todas las listas salen de `hub/tmux/patterns_default.toml` y se amplían con `~/.moolmesh/tmux-patterns.toml` (`flow_words_extra = [...]`).

**Rol por pane (avanzado, opcional):** la opción de tmux `@mool-role` = `supervisado` (todo turno terminado es ámbar), `silencioso` (nunca ámbar) o `auto` (regla A, el default). Se pone con `tmux set-option -p|-w|-s @mool-role …`; nunca se infiere de nombres ni carpetas.

**Qué es configurable hoy:** `[tmux] local_interval` (escala todos los umbrales), `review_expires_minutes` (60), `muted` (silenciar pestañas), `feed_hours` (24), `history_days` (7), `denylist_file`, `hide_project_names`, los servidores LLM (locales o en la nube, ver `TMUX.es.md`), el registro de patrones, `@mool-role`, y por pestaña 🔕 y el orden. **No son configurables:** `green_exit`, `stuck`, `error_red` y las categorías que pueden quedar en ámbar.

## 2. El caso "esperando instrucción"

**Antes del 2026-12-24:** todo agente que se vio trabajar y quedó quieto 2 min quedaba en ámbar hasta que lo miraras, lo marcaras o pasaran 8 h. **Ahora:** regla A con vencimiento de 1 h, roles opcionales y los pendientes guardados entre reinicios. La medición de abajo es de antes del cambio.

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

**Decidido: A + C + D.** Por defecto vale A (origen desconocido → ámbar, en la duda se avisa). El rol `@mool-role` fuerza `supervisado` o `silencioso`. El vencimiento es configurable, con 1 h por defecto.

## 3. Onboarding (versión pública)

**Sin perfiles en el programa.** El default es la regla A, sin LLM y con categorías genéricas. Nada de una estación en particular. Los "perfiles" son **configuraciones de ejemplo** para copiar, en `TMUX.es.md`:

| Ejemplo | Qué cambia | Para quién |
|---|---|---|
| `supervisor` (el default) | Regla A; LLM local opcional | Quien trabaja con pocos agentes y los mira de a uno |
| `solo-alertas` | Agentes con `@mool-role silencioso`; `review_expires_minutes` corto | Quien quiere enterarse solo cuando algo lo necesita |
| `silencioso` | Pestañas silenciadas con 🔕, más `silencioso` | Máquinas compartidas o con datos sensibles |

**Probarlo sin tocar tu tmux:** `mool tmux demo` crea la sesión desechable `mool-demo`, con un agente falso trabajando, uno pidiendo permiso, uno que termina, un error de build, una shell inactiva, un monitor y un servidor. `mool tmux demo --stop` la borra. No usa LLM ni agentes reales.

**LLM:** por API compatible con OpenAI. Local (Ollama, LM Studio, vLLM) o en la nube (OpenAI, OpenRouter) con `key_env`. **En la nube, el contenido redactado de los panes sale de la máquina:** es opt-in, sale un aviso en el log al arrancar y el estado marca `cloud: true`.

## 4. Decisiones tomadas (2026-12-24)

1. Ámbar por turno terminado → **regla A** (solo si la indicación fue tuya o de origen desconocido).
2. Roles → **opcionales y explícitos**, con `@mool-role` de tmux; nunca inferidos.
3. Duración del ámbar → **1 h**, configurable (`review_expires_minutes`).
4. Abrir el popover en la web → **cuenta como visto**.
5. Indicaciones automáticas → **siempre en el historial** (con su chip); solo dejan de pintar ámbar.
6. Perfil por defecto → **no hay perfiles**: el default es la regla A y los perfiles son ejemplos de configuración.
7. Frases de permiso → **registro de patrones TOML** por agente, ampliable por el usuario.
8. Pregunta al usuario al final del turno → **rojo**, con reglas baratas; el LLM solo confirmaría los casos dudosos (pendiente).
