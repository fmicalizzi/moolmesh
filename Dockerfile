# MoolMesh container image (E20 change 7).
# Build from the repository root: docker build -t moolmesh:local .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/data \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN groupadd --system --gid 10001 mool \
    && useradd --system --uid 10001 --gid mool --home-dir /data \
       --shell /usr/sbin/nologin mool

COPY pyproject.toml README.md LICENSE ./
COPY hub ./hub

# No runtime dependencies (dependencies = [] in pyproject.toml).
RUN pip install --no-cache-dir --no-deps . \
    && mkdir -p /data/.moolmesh \
    && chown -R mool:mool /data

USER mool

# MoolMesh state (config.toml, github.db, events.db, logs) lives under HOME.
VOLUME ["/data"]

# Documentation only: no port is published by the image.
EXPOSE 5200

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import json,urllib.request as u; assert json.load(u.urlopen('http://127.0.0.1:5200/health', timeout=4))['status'] == 'healthy'" || exit 1

# Container detection keeps `daemon start` in the foreground; SIGTERM stops it.
CMD ["mool", "daemon", "start", "--host", "0.0.0.0", "--port", "5200"]
