# Modo contenedor oficial

MoolMesh incluye una imagen chica (`Dockerfile` en la raíz del repo) para
correr el observador como servicio con su estado en un solo volumen. La imagen
se basa en `python:3.12-slim`, instala MoolMesh desde el código fuente sin
dependencias (`dependencies = []`), corre con un usuario sin privilegios y
guarda todo bajo `HOME=/data`:

- `VOLUME ["/data"]` — `config.toml`, `github.db`, `events.db`, `workspace.db`
  y los logs viven en `/data/.moolmesh/`.
- `EXPOSE 5200` es **sólo documentación**: la imagen nunca publica el puerto.
- `HEALTHCHECK` llama a `GET /health` y exige `status == "healthy"`.
- `CMD ["mool", "daemon", "start", "--host", "0.0.0.0", "--port", "5200"]`
  queda en primer plano y se detiene limpio con `SIGTERM` (`docker stop`).

La imagen no requiere cuenta, servicio en la nube ni paquete adicional. Se
construye localmente; nada se publica en un registro.

## Construir y correr

```bash
docker build -t moolmesh:local .
docker volume create moolmesh_data
docker run -d --name moolmesh \
    -v moolmesh_data:/data \
    -e MOOLMESH_GITHUB_ONLY=1 \
    -e GITHUB_TOKEN_FILE=/run/secrets/github_token \
    -v "$PWD/secrets/github_token:/run/secrets/github_token:ro" \
    moolmesh:local
```

No agregues `-p`: probá `/health` desde adentro del contenedor (o desde otro
contenedor de la misma red interna):

```bash
docker exec moolmesh python -c \
  "import json,urllib.request as u; print(json.load(u.urlopen('http://127.0.0.1:5200/health', timeout=4))['status'])"
docker stop moolmesh          # manda SIGTERM; el daemon sale 0 en <1 s
docker rm moolmesh
docker run -d --name moolmesh -v moolmesh_data:/data moolmesh:local   # mismo volumen
```

`docker logs moolmesh` muestra la salida en primer plano; el mismo log rota en
`/data/.moolmesh/daemon.log`.

## Dashboard y el chequeo de Host

El dashboard rechaza con **421** cualquier cabecera `Host` que no sea local
(`localhost`, `127.0.0.1`, `::1`, el host de escucha o el nombre de la máquina),
así que el sondeo de `/health` desde adentro del contenedor (`127.0.0.1`)
funciona, pero pedir el dashboard desde otro contenedor o un proxy inverso por
nombre de servicio (por ejemplo `http://moolmesh:5200`) da 421 hasta habilitar
ese nombre:

```toml
# /data/.moolmesh/config.toml
[dashboard]
allowed_hosts = ["moolmesh"]
```

Agregá el nombre de proxy o servicio que realmente uses (la misma clave
`[dashboard] allowed_hosts` documentada en el README para nombres no locales).

## Detección de contenedor y parada limpia

`mool daemon start` normalmente hace doble fork al fondo. Dentro de un
contenedor queda en primer plano:

- existe `/.dockerenv` o `/run/.containerenv`, o
- la variable de entorno `container` no está vacía (Podman, etc.), o
- se pone explícitamente `MOOLMESH_FOREGROUND=1`.

Ya no hace falta `INVOCATION_ID` (sólo existe bajo systemd). `SIGTERM` (lo que
manda `docker stop`) se maneja como apagado ordenado: el servidor HTTP, los
harvesters y los stores se cierran, `mool daemon start` imprime
`MoolMesh daemon stopped` y sale con código **0** — mucho antes de los 10 s de
gracia de `docker stop`.

`docker stop` sobre un contenedor corriendo nunca manda `SIGKILL` salvo que el
proceso ignore `SIGTERM`; con este modo no lo hace.

## `/health` sin carpetas de agentes locales

Un contenedor normalmente no tiene `~/.claude`, `~/.codex`, `~/.opencode`, etc.
Los watchers de proveedores simplemente encuentran cero archivos y terminan sus
ciclos, así que `/health` queda `healthy`. Para un modo **sólo GitHub**
explícito (sin ningún watcher local) poné una de estas opciones:

```toml
# /data/.moolmesh/config.toml
[daemon]
github_only = true
```

```bash
MOOLMESH_GITHUB_ONLY=1 mool daemon start
```

`MOOLMESH_GITHUB_ONLY` (`1/true/yes/on` o `0/false/no/off`) gana sobre la clave
de config. En este modo la lista de watchers de `/health` queda vacía y el
estado sigue siendo `healthy`; los harvesters de GitHub, el dashboard y las
herramientas MCP siguen funcionando. Sin el flag, `/health` también es
`healthy` cuando faltan las carpetas de agentes porque cada watcher completa su
ciclo con cero archivos. En este modo `get_portfolio_production` igual muestra
cada repo seguido con datos de GitHub cacheados, marcado
`sessions_measurable: false` / `sessions_basis: "no_local_sessions"` (cambio
9), y las herramientas MCP locales de sólo lectura sirven las tablas de
coordinación y `activity.v1`.

## Secretos por archivo

Toda variable de entorno de secreto acepta una variable compañera `*_FILE` que
apunta a un archivo con el valor (sin espacios al principio/final):

| Variable | Variante archivo | Uso |
|---|---|---|
| `GITHUB_TOKEN` | `GITHUB_TOKEN_FILE` | API de GitHub (token global) |
| `LLM_API_KEY` | `LLM_API_KEY_FILE` | cliente LLM |
| `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `TOGETHER_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY` | `<NAME>_FILE` | claves LLM por proveedor |
| cualquier `<NAME>` configurado como `key_env` de tmux | `<NAME>_FILE` | servidores LLM de tmux |

Los valores de configuración también aceptan `file:/ruta` o `env:VAR`, p. ej.
`[github.tokens] acme = "file:/run/secrets/acme"` (ver
[`COORDINATION.es.md`](COORDINATION.es.md)). Los valores se leen al ejecutar y
nunca se loguean ni se imprimen; `mool doctor` sólo lista qué dueños tienen
token.

El `mool` de la imagen es el entrypoint instalado; lee esos archivos dentro del
contenedor. Montalos en sólo lectura bajo `/run/secrets/` (o como `secrets` de
Compose) y no los metas en la imagen.

## Ejemplo de Compose (neutro)

```yaml
# docker-compose.yml — sólo nombres ficticios
services:
  moolmesh:
    build: .
    image: moolmesh:coordinacion-test
    restart: unless-stopped
    environment:
      TZ: America/Costa_Rica
      HOME: /data
      MOOLMESH_GITHUB_ONLY: "1"
      GITHUB_TOKEN_FILE: /run/secrets/github_token
    volumes:
      - mool_data:/data
      - ./config.toml:/data/.moolmesh/config.toml:ro
    secrets:
      - github_token
    # Sin `ports:` — la API queda interna; se llega por la red interna o un
    # proxy inverso en la misma red.
    healthcheck:
      test: ["CMD", "python", "-c", "import json,urllib.request as u; assert json.load(u.urlopen('http://127.0.0.1:5200/health', timeout=4))['status'] == 'healthy'"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 30s

volumes:
  mool_data: {}

secrets:
  github_token:
    file: ./secrets/github_token
```

`./config.toml` registra los repos (`[[repos]]`) y puede poner
`[daemon] github_only = true` en vez de la variable de entorno. Para varios
dueños, configurá `[github.tokens]` con un secreto `file:` por dueño; no pongas
valores de token en el Compose.

## Persistencia y actualizaciones

El volumen nombrado guarda todo el estado. Borrar y recrear el contenedor con
el mismo volumen conserva `github.db`, `events.db`, configuración y logs; sólo
una imagen nueva (reconstruida desde un checkout más nuevo) corre código nuevo.
Después de reconstruir, recreá el contenedor con el mismo volumen; las
migraciones pendientes de `github.db` corren al arrancar.

```bash
docker build -t moolmesh:local .
docker rm -f moolmesh
docker run -d --name moolmesh -v moolmesh_data:/data moolmesh:local
```

El estado del `HEALTHCHECK` se ve con `docker inspect`; un orquestador externo
puede usarlo para reinicios, pero la imagen nunca publica puertos ni escribe
fuera de `/data`.
