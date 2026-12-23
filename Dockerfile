FROM node:22-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
# libarchive reads the contents of .7z and .rar archives.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libarchive13t64 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/grabbelkiste ./grabbelkiste
RUN uv sync --frozen --no-dev --no-editable
COPY --from=frontend /src/dist ./static
COPY LICENSE ./
COPY docker/entrypoint.sh /entrypoint.sh

ENV GRABBELKISTE_CONFIG_DIR=/config GRABBELKISTE_STATIC_DIR=/app/static PUID=1000 PGID=1000
VOLUME /config
EXPOSE 8789
ENTRYPOINT ["/entrypoint.sh"]
CMD ["/app/.venv/bin/python", "-m", "grabbelkiste"]
