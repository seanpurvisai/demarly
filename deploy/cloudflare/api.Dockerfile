# API image for the Cloudflare kit and the self-hosted Docker Compose stack. No secrets are baked in:
# configuration comes from the container environment at start. Runs as the unprivileged `demarly` user.
# The VPS connector binaries are built from source so the digests the API pins always match.
FROM golang:1.25-bookworm@sha256:3b4a11519ad929d1e1d261a12cff056f0c85b735253d7d861346b9c6f8b36437 AS vps
WORKDIR /src
COPY vps-connector/go.mod vps-connector/go.sum ./
RUN go mod download
COPY vps-connector/ ./
RUN for arch in amd64 arm64; do \
      CGO_ENABLED=0 GOOS=linux GOARCH=$arch go build -trimpath -buildvcs=false -o /out/demarly-vps-linux-$arch . ; \
    done

# Build the guest release once per API image and carry its checksum with it.
FROM node:25-bookworm-slim@sha256:81db02c4b671288a03915da9534dbd54f96d0e7c24d80ccc54f5b36b2e684370 AS managed-agent
WORKDIR /src
COPY runtime/managed-agent/package.json runtime/managed-agent/package-lock.json runtime/managed-agent/README.md ./
COPY runtime/managed-agent/bin ./bin
COPY runtime/managed-agent/deploy ./deploy
COPY runtime/managed-agent/scripts/pack-release.js ./scripts/pack-release.js
COPY runtime/managed-agent/src ./src
RUN npm run pack:release

# Offline x11vnc, websockify and noVNC for the agent screen. Managed VMs (Ubuntu 24.04, amd64) cannot
# reach apt, so the API uploads this digest-pinned bundle when a VM lacks them.
FROM --platform=linux/amd64 ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS screen-tools
COPY runtime/screen-tools/build-bundle.sh runtime/screen-tools/install.sh /src/
RUN sh /src/build-bundle.sh /out

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS build
WORKDIR /app/api
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv==0.11.25
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY deploy/cloudflare/r2-requirements.txt /tmp/r2-requirements.txt
RUN uv export --locked --no-dev --no-emit-project --no-hashes -o /tmp/locked-api.txt \
    && uv pip install --python .venv/bin/python -c /tmp/locked-api.txt -r /tmp/r2-requirements.txt

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG API_CONTAINER_REVISION=1
LABEL com.demarly.api-revision=${API_CONTAINER_REVISION}
ENV PATH="/app/api/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DEMARLY_NO_ENV_FILE=1 DATA_DIR=/app/data VPS_RELEASE_DIR=/app/releases/vps \
    DEMARLY_BOAT_RELEASE_DIR=/app/releases/managed-agent \
    DEMARLY_BOAT_SCREEN_TOOLS_DIR=/app/releases/screen-tools
# Hosted browser sessions still start the Playwright driver locally to connect over CDP.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --no-create-home demarly && install -d -o demarly /app/data
WORKDIR /app/api
COPY --from=build /app/api/.venv .venv
RUN python -m playwright --version
COPY api/demarly demarly
COPY db/migrations /app/db/migrations
COPY --from=vps /out /app/releases/vps
COPY --from=managed-agent /src/dist/ /app/releases/managed-agent/
COPY --from=screen-tools /out/ /app/releases/screen-tools/
COPY skills/demarly/VPS-SETUP-MESSAGE.md /app/skills/demarly/VPS-SETUP-MESSAGE.md
USER demarly
EXPOSE 8100
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8100/api/health', timeout=4).close()"]
CMD ["python", "-m", "demarly.scripts.serve", "--host", "0.0.0.0", "--port", "8100"]
