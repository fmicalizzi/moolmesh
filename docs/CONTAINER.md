# Official container mode

MoolMesh ships a small image (`Dockerfile` at the repository root) for running
the observer as a service with its state in one volume. The image is based on
`python:3.12-slim`, installs MoolMesh from source with no dependencies
(`dependencies = []`), runs as an unprivileged user and keeps everything under
`HOME=/data`:

- `VOLUME ["/data"]` — `config.toml`, `github.db`, `events.db`, `workspace.db`
  and logs live in `/data/.moolmesh/`.
- `EXPOSE 5200` is **documentation only**: the image never publishes the port.
- `HEALTHCHECK` calls `GET /health` and requires `status == "healthy"`.
- `CMD ["mool", "daemon", "start", "--host", "0.0.0.0", "--port", "5200"]`
  stays in the foreground and stops cleanly on `SIGTERM` (`docker stop`).

No account, cloud service or package is required by the image. The image is
built locally; nothing is pushed to a registry.

## Build and run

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

Do not add `-p`: probe `/health` from inside the container (or from another
container on the same internal network):

```bash
docker exec moolmesh python -c \
  "import json,urllib.request as u; print(json.load(u.urlopen('http://127.0.0.1:5200/health', timeout=4))['status'])"
docker stop moolmesh          # sends SIGTERM; the daemon exits 0 in <1 s
docker rm moolmesh
docker run -d --name moolmesh -v moolmesh_data:/data moolmesh:local   # same volume
```

`docker logs moolmesh` shows the foreground output; the same log is rotated in
`/data/.moolmesh/daemon.log`.

## Dashboard and the Host check

The dashboard rejects any `Host` header that is not local (`localhost`,
`127.0.0.1`, `::1`, the bind host or the machine name) with **421**, so the
`/health` probe from inside the container (`127.0.0.1`) works, but requesting
the dashboard from another container or a reverse proxy by service name (for
example `http://moolmesh:5200`) answers 421 until that name is allowed:

```toml
# /data/.moolmesh/config.toml
[dashboard]
allowed_hosts = ["moolmesh"]
```

Add the proxy or service name you actually use (the same `[dashboard]
allowed_hosts` key documented in the README for non-local names).

## Container detection and clean stop

`mool daemon start` normally double-forks into the background. In a container
it stays in the foreground:

- `/.dockerenv` or `/run/.containerenv` exists, or
- the `container` environment variable is non-empty (Podman, etc.), or
- `MOOLMESH_FOREGROUND=1` is set explicitly.

`INVOCATION_ID` is no longer required (it only exists under systemd).
`SIGTERM` (what `docker stop` sends) is handled as a graceful shutdown: the
HTTP server, harvesters and stores close, `mool daemon start` prints
`MoolMesh daemon stopped` and exits with code **0** — well before the 10 s
`docker stop` grace period.

`docker stop` on a running container never sends `SIGKILL` unless the process
ignores `SIGTERM`; with this mode it does not.

## `/health` without local agent folders

A container usually has no `~/.claude`, `~/.codex`, `~/.opencode`, etc. The
provider watchers simply find zero files and finish their cycles, so `/health`
stays `healthy`. For an explicit **GitHub-only** mode (no local provider
watchers at all) set one of:

```toml
# /data/.moolmesh/config.toml
[daemon]
github_only = true
```

```bash
MOOLMESH_GITHUB_ONLY=1 mool daemon start
```

`MOOLMESH_GITHUB_ONLY` (`1/true/yes/on` or `0/false/no/off`) wins over the
config key. In this mode the watcher list in `/health` is empty and the status
is still `healthy`; the GitHub harvesters, dashboard and MCP tools keep
working. Without the flag, `/health` is also `healthy` when the agent folders
are absent because every watcher completes its cycle with zero files. In this
mode `get_portfolio_production` still shows every followed repo with cached
GitHub data, marked `sessions_measurable: false` / `sessions_basis:
"no_local_sessions"` (change 9), and the local read-only MCP tools serve the
coordination tables and `activity.v1`.

## Secrets by file

Every secret environment variable accepts a companion `*_FILE` variable that
points to a file containing the value (stripped of surrounding whitespace):

| Variable | File variant | Used by |
|---|---|---|
| `GITHUB_TOKEN` | `GITHUB_TOKEN_FILE` | GitHub API (global token) |
| `LLM_API_KEY` | `LLM_API_KEY_FILE` | LLM client |
| `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `TOGETHER_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY` | `<NAME>_FILE` | provider-specific LLM keys |
| any `<NAME>` configured as tmux `key_env` | `<NAME>_FILE` | tmux LLM servers |

Configuration values also accept `file:/path` or `env:VAR`, e.g.
`[github.tokens] acme = "file:/run/secrets/acme"` (see
[`COORDINATION.md`](COORDINATION.md)). Values are read at run time and are
never logged or printed; `mool doctor` lists only which owners have a token.

The image's `mool` entrypoint is the installed console script; it reads these
files inside the container. Mount them read-only under `/run/secrets/` (or as
Compose `secrets`) and do not bake them into the image.

## Example Compose (neutral)

```yaml
# docker-compose.yml — fictional names only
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
    # No `ports:` — keep the API internal; reach it through the internal
    # network or a reverse proxy on the same network.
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

`./config.toml` registers the repos (`[[repos]]`) and may set
`[daemon] github_only = true` instead of the environment variable. For several
owners, configure `[github.tokens]` with one `file:` secret per owner; do not
put token values in the Compose file.

## Persistence and upgrades

The named volume holds all state. Removing and recreating the container with
the same volume keeps `github.db`, `events.db`, configuration and logs; only a
new image (rebuilt from a newer checkout) runs new code. After rebuilding,
recreate the container with the same volume; pending `github.db` migrations
run on startup.

```bash
docker build -t moolmesh:local .
docker rm -f moolmesh
docker run -d --name moolmesh -v moolmesh_data:/data moolmesh:local
```

The `HEALTHCHECK` status is visible with `docker inspect`; an external
orchestrator may use it for restarts, but the image itself never publishes
ports or writes outside `/data`.
