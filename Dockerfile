FROM node:24.14.0-bookworm-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build && test -s dist/index.html && test -s dist/index.html.br && test -s dist/index.html.gz

FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM python:3.15.2-slim AS build

COPY --from=uv /uv /bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.15.2-slim
LABEL org.opencontainers.image.title="Turnix"
ENV TURNIX_MIGRATIONS_DIR=/var/lib/turnix/migrations \
    TURNIX_SPA_STATIC_DIR=/app/frontend/dist
WORKDIR /app
RUN useradd --system --no-create-home --uid 10001 turnix \
    && install -d -o turnix -g turnix /var/lib/turnix/migrations
COPY --from=build /app/.venv /app/.venv
COPY LICENSE /app/LICENSE
COPY --from=frontend /frontend/dist /app/frontend/dist
COPY --chown=turnix:turnix migrations/boe/ /var/lib/turnix/migrations/
USER turnix
EXPOSE 8000
ENTRYPOINT ["/app/.venv/bin/turnix"]
CMD ["serve", "--host", "0.0.0.0"]
