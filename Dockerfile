# Один образ: React собирается на первой стадии, FastAPI раздаёт его вместе с API.
FROM node:24-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HUB_HOST=0.0.0.0 \
    HUB_PORT=8100 \
    HUB_DATA=/app/data \
    HUB_WEB_DIST=/app/web

WORKDIR /app
COPY server/requirements.txt .
RUN pip install -r requirements.txt

COPY server/hub ./hub
COPY --from=web /web/dist ./web

RUN useradd --create-home --uid 1000 hub && mkdir -p /app/data && chown hub:hub /app/data
USER hub

EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=4)"
CMD ["python", "-m", "hub", "serve"]
