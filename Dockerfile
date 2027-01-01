FROM node:22-slim AS frontend-builder

WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    STATIC_DIR=/app/static \
    HOSTING_DB_PATH=/app/data/hosting.db \
    TZ=Asia/Hong_Kong

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# tzdata lets TZ (default Asia/Hong_Kong) control container/browser time.
# xdotool closes the Chromium window through X11 so the profile flushes before
# capture. Chromium runs as unprivileged appuser without SYS_ADMIN/user
# namespaces, so the backend launches it with --no-sandbox; see vnc_login.py.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        chromium \
        xvfb \
        x11vnc \
        xdotool \
        fonts-liberation \
        ca-certificates \
        tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix

COPY backend/app ./app
COPY --from=frontend-builder /frontend/dist ./static

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data \
    && chmod 700 /app/data \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/api/health')"

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
