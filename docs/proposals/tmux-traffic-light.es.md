# Propuesta: el semáforo del observador de tmux

English: [tmux-traffic-light.md](tmux-traffic-light.md)

> Estado: **Decidido 2026-12-24: Modelo B**, completo, con los arreglos del Modelo A; implementado en `hub/tmux/attention.py`. El LLM ya no opina del color. Este documento queda como registro de la decisión; la referencia vigente es `docs/TMUX.es.md`.
> Medición: una traza de 45 min sobre una máquina real (74 panes: 25 de Claude Code, 19 de OpenCode y el resto shells, monitores y logs), un barrido cada ~5,7 s, 441 barridos. La traza guarda **solo** estados, colores, banderas y edades por pane; ningún texto de pantalla.

## 1. Cómo funciona hoy (una página)

Cada barrido (cada 5 s en local) mira la cola de cada pane y le asigna un **estado** con la primera regla que coincide:

| # | Condición | Estado | Color |
|---|---|---|---|
| 1 | tmux dice que el proceso murió | MUERTO | rojo |
| 2 | en las últimas 15 líneas hay "Allow / Do you want to / (y/n)…" | ESPERA | rojo |
| 3 | es una shell y en las últimas 6 líneas hay un error | ERROR | rojo |
| 4 | hay "esc (to) interrupt" y la pantalla cambió hace < 10 min | ACTIVO | verde |
| 5 | igual que 4, pero sin cambios hace ≥ 10 min | TRABADO | rojo |
| 6 | es un agente y la pantalla cambió hace < 2 h | QUIETO | ámbar ("terminó, espera instrucción") |
| 7 | no es shell ni agente: < 10 min sin cambios → verde, ≥ 10 min → ámbar | QUIETO | verde/ámbar |
| 8 | el resto | QUIETO | gris |

"La pantalla cambió" es una huella (hash) de la captura. La **primera vez** que se ve un pane, su "último cambio" se toma de la actividad de su **ventana** en tmux.

Qwen propone un color junto con la frase. Se usa si describe la pantalla actual. Puede subir o bajar el color programático, salvo apagar un rojo programático.

La **pestaña** toma el peor color de sus panes: rojo > ámbar > verde > gris.

## 2. Lo que se midió

| Medida | Resultado |
|---|---|
| Panes que pasaron por ámbar al menos una vez | 40 de 74 |
| Muestras por color (final) | ámbar 15 805 · gris 11 464 · verde 3 156 · rojo 2 209 |
| Cambios de pantalla que son **solo** spinner, reloj o contadores | **49 %** (1 805 de 3 719) |
| Claude: el registro dice *busy* → el pane está verde | **100 %** (454 de 455) |
| Claude: el registro dice *shell* (Claude corriendo un comando, o sea trabajando) → el pane está verde | **1 %** (23 de 2 605; el 99 % sale **ámbar**) en 7 panes distintos |
| Claude: el registro dice *idle* y su último evento tiene > 2 h → el pane sigue **ámbar** | **72 %** de esas muestras (5 733 de 7 938) |
| OpenCode (carpetas con un solo pane, sin mezclar sesiones) con un evento en el último minuto → ámbar en vez de verde | ~13 % |
| OpenCode: huecos entre tramos "trabajando" | n = 10, mediana **57 s**; 5 < 60 s, 7 < 2 min |
| OpenCode: del primer evento de la sesión hasta el verde | mediana 1 s, máx 91 s |
| Origen de los rojos | **Qwen 1 762** (4 panes) vs programático 447 (3 panes: 441 son **un** error viejo al final de una shell que no se va nunca, 6 son permisos) |
| Parpadeo (cambios de color por pane y hora) | media 2,6 (Claude), 2,5 (OpenCode); máx 21 |
| Ámbar mientras el pane está **a la vista** (pane y ventana activos, sesión adjunta) | 425 de 15 805 muestras |

No se pudo medir el retraso de Claude al empezar o terminar de trabajar: en los 45 min ningún Claude pasó de *idle* a *busy*. Solo hubo idas y vueltas *busy* ↔ *shell*.

### Qué explica lo que se ve en la página

1. **"Pasan a ámbar cuando deberían estar en verde."**
   - Claude, mientras corre un comando, no muestra "esc to interrupt" y cae a la regla 6: ámbar.
   - OpenCode pierde la marca entre un paso y otro, por unos 60 s.
2. **"Tardan en volver a gris / se quedan en ámbar."** La primera vez que se ve un pane, su "último cambio" se toma de la actividad de su **ventana**. Si en la ventana hay otro pane trabajando, un agente quieto hace días queda ámbar por 2 horas, y vuelve a pasar con cada reinicio.
3. **"Pestañas en rojo con cosas trabajando."**
   - El rojo es "peor gana".
   - 8 de cada 10 rojos los pone Qwen sobre panes quietos.
   - Un error viejo al final de una shell queda rojo para siempre.
4. **"Cambió hace X" miente**: la mitad de los cambios de pantalla son el spinner o un reloj.

## 3. Modelos posibles

### Modelo A — Arreglos puntuales sobre las reglas de hoy
- La huella ignora spinners, relojes, cronómetros ("7m 47s") y contadores de tokens.
- La primera vez que se ve un pane, "último cambio" = desconocido; no se toma la actividad de la ventana.
- Claude: el estado del registro (*busy* y *shell* = trabajando; *idle* = quieto) manda sobre la pantalla.
- Qwen puede subir hasta **ámbar**, nunca a rojo.
- Un error al final de una shell es rojo 10 min y después pasa a ámbar ("terminó con error").
- La pestaña sigue con "peor gana".

**Pro:** poco código y fácil de explicar.
**Contra:** no corrige el parpadeo de OpenCode ni la pestaña roja con trabajo adentro, y los umbrales siguen fijos.

### Modelo B — Dos ejes: actividad y atención (recomendado)

Cada pane tiene dos datos separados:
- **Actividad**: trabajando / quieto / muerto.
- **Atención**: te necesita / para revisar / nada.

El color sale de combinarlos y la pestaña muestra los dos por separado.

- **Actividad**, con las señales en orden de autoridad:
  1. el registro de Claude (*busy* o *shell* = trabajando);
  2. el último evento de moolmesh de la sesión mapeada (< 1 barrido largo = trabajando);
  3. la pantalla con huella normalizada y la marca "esc interrupt".

  Con **histéresis**: entrar a "trabajando" es inmediato; salir pide que no haya actividad durante `salida_verde` (con el piso que dan los datos, unos 2 min).
- **Atención**:
  - *te necesita* (rojo): permiso o pregunta, proceso muerto, trabado, error reciente. Solo por reglas, no por Qwen.
  - *para revisar* (ámbar): terminó de trabajar, porque se vio la transición, o Qwen lo marca, y **todavía no lo miraste**.
  - *nada*.
- **"Visto"**: un ámbar pasa a gris cuando el pane estuvo a la vista (pane y ventana activos, sesión adjunta y el cliente con actividad) después de que terminó.
- **Color del pane**: rojo si te necesita; si no, verde si trabaja; si no, ámbar si es para revisar; si no, gris.

**Pro:**
- Ataca las cuatro causas.
- Rojo vuelve a significar "te necesita".
- La pestaña puede decir "trabajando" y "1 te necesita" a la vez.

**Contra:** más estado por pane (el momento en que terminó, si se vio), un poco más de código y de documentación.

### Modelo C — Actividad como tasa
Puntaje continuo de actividad: cambios reales de pantalla y eventos de moolmesh en una ventana deslizante (p. ej. 3 min), con umbrales para verde, ámbar y gris.

**Pro:** suave, sin parpadeo.
**Contra:**
- Difícil de explicar ("¿por qué está ámbar?").
- Mezcla actividad con atención.
- Un permiso pendiente con la pantalla quieta parece "nada".

## 4. Recomendación

**Modelo B, con los arreglos del Modelo A incluidos**: huella normalizada, sin actividad de ventana en la primera vista, el registro de Claude como autoridad, y Qwen limitado a ámbar.

Todos los tiempos se expresan en **barridos**, con un piso absoluto. Así, si se cambia el intervalo de refresco, el comportamiento se reescala solo.

### Parámetros propuestos (S = intervalo de barrido local, hoy 5 s)

| Parámetro | Valor | Con S = 5 s | Por qué |
|---|---|---|---|
| `salida_verde` (sin actividad para dejar de estar trabajando) | máx(24·S, 120 s) | 120 s | 7 de 10 huecos de OpenCode duran < 2 min |
| `entrada_color` (cuánto se sostiene una condición no roja para cambiar de color) | máx(2·S, 10 s) | 10 s | evita parpadeos de un barrido |
| `trabado` (marca de trabajo sin cambios reales ni eventos) | máx(120·S, 10 min) | 10 min | igual que hoy, pero con huella normalizada |
| `error_rojo` (un error al final queda rojo) | máx(120·S, 10 min) | 10 min | después pasa a "para revisar" |
| `revisar_vence` (un ámbar no visto pasa a gris solo) | 8 h | 8 h | no perder un "terminó" de la noche |
| Qwen puede poner | ámbar como máximo | — | 8 de cada 10 rojos eran suyos |
| Prioridad de señales de actividad | registro de Claude > eventos de moolmesh > pantalla | — | el registro coincide al 100 % con *busy* |

## 5. Color de la pestaña

En este modelo **rojo = te necesita**. No significa "activo".

**Propuesta:**
- El punto de color de la pestaña muestra su **actividad**: verde si algún pane trabaja; si no, ámbar si alguno es "para revisar"; si no, gris.
- La **atención** va aparte, como distintivos con número: `🔴 1` (te necesita) y `🟡 2` (para revisar). El borde de la tarjeta se pone rojo solo si hay algo que te necesita.
- Debajo del título, una **tira de puntos**, un punto por pane, en el orden de tmux, con su color. Así se ve de un vistazo qué pane es.

**Alternativas:**
- Solo la tira de puntos, sin color de pestaña. Es más neutra, pero cuesta más leer el estado general.
- Mantener "peor gana" con el rojo limitado a "te necesita". Es más simple, pero esconde que hay trabajo en curso.

## 6. Qué cambiaría en la UI
- **Pane:** un punto de color con dos significados posibles: actividad, o atención si la hay. El motivo, en palabras: "trabajando", "te necesita: pide permiso", "para revisar: terminó hace 3 min".
- **Pestaña:** punto de actividad, distintivos 🔴/🟡 con número y la tira de puntos.
- **Contadores de arriba:** "te necesitan", "para revisar", "trabajando" y "quietos".
- **Panel en vivo:** los eventos pasan a ser los de los dos ejes: "empezó a trabajar", "terminó", "te necesita", "visto".
- **"Cambió hace X":** pasa a usar la huella normalizada y, si hay sesión mapeada, el último evento de moolmesh ("último evento hace X").

## 7. Riesgos y preguntas abiertas
- **"Visto"** depende de que tmux tenga un cliente adjunto. Si mirás desde la web y no desde la terminal, no hay "visto". Opción: un botón "marcar visto" en la página.
- **El registro de Claude** solo existe para Claude local. Para los otros agentes, la actividad depende del mapeo "probable" y de la pantalla.
- **¿Qwen debería opinar del color?** Con el Modelo B, su papel puede quedar solo en la frase y en la categoría.
